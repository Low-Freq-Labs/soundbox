"""Ordinary per-field writers use generated encrypted libraries, never live sources."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from soundbox import metadata_fields, rekordbox_metadata_field_store as fields
from soundbox import rekordbox_hot_cue_profile as analysed
from soundbox import rekordbox_metadata_store as legacy, rekordbox_metadata_pilot as pilot
from soundbox.rekordbox_write import _connect, _digest, _owned_inactive_journal
from soundbox.rekordbox_write import ConflictError, RecoveryRequired, WriteProofError
from soundbox.state_repository import StateRepository, StateChangedError
from tests import test_rekordbox_scalar_pilot as scalar_fixture
from tests import test_rekordbox_album_pilot as album_fixture
from tests import test_rekordbox_genre_pilot as genre_fixture
from tests import test_rekordbox_label_pilot as label_fixture
from tests import test_rekordbox_metadata_store as text_fixture

_FIXTURES = dict(year=scalar_fixture.ScalarPilot, release_date=scalar_fixture.ReleaseDatePilot,
    comments=scalar_fixture.CommentsPilot, play_count=scalar_fixture.PlayCountPilot,
    rating=scalar_fixture.RatingPilot, color=scalar_fixture.ColorPilot,
    hot_cue_auto_load=scalar_fixture.HotCueAutoLoadPilot, key=scalar_fixture.KeyPilot,
    lyricist=scalar_fixture.LyricistPilot, album=album_fixture.AlbumPilot,
    genre=genre_fixture.GenrePilot, label=label_fixture.LabelPilot)


class AnalysedFieldStore(unittest.TestCase):
    def fixture(self):
        case = text_fixture.NativeMetadataStore()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.enterContext(mock.patch.object(text_fixture.cues, '_installed_version', return_value=fields.APPLICATION_VERSION))
        reference = json.loads((Path(__file__).parent / 'fixtures' /
            'native-hot-cue-auto-load-analysed-688.json').read_bytes())['cases'][0]
        audio = case.root / 'generated.wav'
        audio.write_bytes(b'generated audio must stay exact')
        values = dict(reference['target_before'], FileType=11, ServiceID=0, ContentLink=14,
                      AlbumID='', FolderPath=str(audio), ReleaseYear=0)
        case.mutate('UPDATE djmdContent SET ' + ','.join('"' + key + '"=?' for key in values)
                    + " WHERE ID='1'", tuple(values.values()))
        case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",
                    (reference['counter_before'],))
        case.mutate("INSERT INTO djmdContent(ID,Title,UUID,FolderPath,rb_local_deleted) "
                    "VALUES ('2','Untouched','foreign-uuid','/synthetic/other.wav',0)")
        authority = fields.FieldAuthority(str(case.database), '123', case.schema,
            'hot_cue_auto_load', analysed.PROFILE, accepted=True, format=fields.AUTHORITY_FORMAT_V2)
        writer = fields.SourceMetadataFieldStore(authority, case.root / 'data')
        request = dict(operation_id='a' * 32, library_id='123', track_id='1', track_uuid=text_fixture.UUID,
            path=str(audio), field='hot_cue_auto_load', expected='on', raw_expected='on', value='',
            timestamp=reference['target_after']['updated_at'], format=analysed.REQUEST_FORMAT,
            profile=analysed.PROFILE)
        return case, writer, request

    def test_generated_encrypted_both_native_windows_preserve_other_rows_audio_xml_and_companions(self):
        case, writer, first = self.fixture()
        references = json.loads((Path(__file__).parent / 'fixtures' /
            'native-hot-cue-auto-load-analysed-688.json').read_bytes())['cases']
        companions = {}
        for suffix in ('.DAT', '.EXT', '.2EX'):
            path = case.root / ('generated' + suffix)
            path.write_bytes(b'opaque companion ' + suffix.encode())
            companions[path] = path.read_bytes()
        xml = writer.xml.read_bytes()
        audio = Path(first['path']).read_bytes()
        for index, reference in enumerate(references):
            request = dict(first, operation_id=str(index + 1) * 32,
                expected=reference['target_before']['HotCueAutoLoad'],
                raw_expected=reference['target_before']['HotCueAutoLoad'],
                value=reference['target_after']['HotCueAutoLoad'], timestamp=reference['target_after']['updated_at'])
            before = case.state()
            connection = _connect(case.database, readonly=True)
            try:
                old = fields._snapshot(connection, request)
            finally:
                connection.close()
            saved = writer.apply(request)
            self.assertEqual(saved, dict(old['target'], **reference['target_after']))
            after = case.state()
            self.assertEqual({table for table in before['tables'] if before['tables'][table] != after['tables'][table]},
                             {'djmdContent', 'agentRegistry'})
            self.assertEqual(before['schema'], after['schema'])
            self.assertEqual(before['metadata'], after['metadata'])
            self.assertEqual(case.mutate("SELECT Title,UUID FROM djmdContent WHERE ID='2'"),
                             [('Untouched', 'foreign-uuid')])
            self.assertEqual(writer.xml.read_bytes(), xml)
            self.assertEqual(Path(first['path']).read_bytes(), audio)
            self.assertEqual({path: path.read_bytes() for path in companions}, companions)
            with mock.patch.object(writer, '_apply_rows', side_effect=AssertionError('Receipt replay wrote SQL')):
                self.assertEqual(writer.apply(request), saved)
            self.assertEqual(case.state(), after)
            record = json.loads(writer._receipt_path(request['operation_id']).read_bytes())
            self.assertEqual((record['format'], record['profile']), (fields.FORMAT_V2, analysed.PROFILE))

    def test_v1_v2_permissions_coexist_without_default_lookup_or_ambiguous_selection(self):
        case, writer, _request = self.fixture()
        old = replace(writer.authority, profile=fields.profile_for('hot_cue_auto_load'), format=fields.AUTHORITY_FORMAT)
        for authority in (old, writer.authority):
            path = case.root / 'data' / fields.authority_filename(authority.field, profile=authority.profile)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(asdict(authority)))
        self.assertEqual(fields.load_authorities(case.root / 'data', case.database, '123'),
                         {'hot_cue_auto_load': old})
        catalog = fields.load_profile_authorities(case.root / 'data', case.database, '123')
        self.assertEqual(catalog, {('hot_cue_auto_load', old.profile): old,
                                  ('hot_cue_auto_load', analysed.PROFILE): writer.authority})
        with self.assertRaises(WriteProofError):
            fields.select_profiles(('hot_cue_auto_load',), catalog)
        self.assertEqual(fields.select_profiles(('hot_cue_auto_load',),
            {('hot_cue_auto_load', analysed.PROFILE): writer.authority}), {'hot_cue_auto_load': analysed.PROFILE})
        for catalog in ({}, {('hot_cue_auto_load', 'unknown'): writer.authority}):
            with self.assertRaises(WriteProofError):
                fields.select_profiles(('hot_cue_auto_load',), catalog)
        self.assertEqual(fields.profile_for('hot_cue_auto_load'), pilot.HOT_CUE_AUTO_LOAD_FIELD_PROFILE)
        with self.assertRaises(WriteProofError):
            replace(writer.authority, format=fields.AUTHORITY_FORMAT)

    def test_request_and_journal_profile_substitution_refuse_without_sql_or_evidence_loss(self):
        case, writer, request = self.fixture()
        before = case.state()
        for change in ({'format': fields.FORMAT}, {'profile': pilot.HOT_CUE_AUTO_LOAD_FIELD_PROFILE},
                       {'field': 'year'}, {'raw_expected': 'ON'}):
            with self.subTest(change=change), self.assertRaises(WriteProofError):
                writer.apply(dict(request, **change))
            self.assertEqual(case.state(), before)
        old_request = {key: value for key, value in request.items() if key not in ('format', 'profile')}
        with self.assertRaises(WriteProofError):
            writer.apply(old_request)
        writer.apply(request)
        path = writer._receipt_path(request['operation_id'])
        original = path.read_bytes()
        record = json.loads(original)
        for change in ({'format': fields.FORMAT}, {'profile': pilot.HOT_CUE_AUTO_LOAD_FIELD_PROFILE}):
            path.write_text(json.dumps({**record, **change}))
            with self.assertRaises(RecoveryRequired):
                writer.apply(request)
        path.write_bytes(original)

    def test_v2_retirement_requires_exact_canonical_proof_and_replays_without_sql(self):
        case, writer, request = self.fixture()
        saved = writer.apply(request)
        entry = writer.retirement_entry(request)
        self.assertEqual(set(entry), {'format', 'source', 'library_id', 'request', 'proof_sha256', 'marker_sha256'})
        self.assertEqual(entry['format'], fields.RETIREMENT_FORMAT_V2)
        self.assertEqual(entry['request']['profile'], analysed.PROFILE)
        repository = StateRepository(case.root / 'canonical/library.json')
        repository.load()
        path = ('settings', 'ack')
        repository.save({'settings': {'ack': entry}})
        proof = repository.verify_selected_values({path: entry})
        fields.retire_acknowledged_receipt(case.root / 'data', entry, repository=repository,
            verification=proof, acknowledgement_path=path)
        marker = json.loads(writer._receipt_path(request['operation_id']).read_bytes())
        self.assertEqual((marker['format'], marker['profile']), (fields.ACK_FORMAT_V2, analysed.PROFILE))
        with mock.patch.object(writer, '_apply_rows', side_effect=AssertionError('Retired ACK replay wrote SQL')):
            self.assertEqual(writer.apply(request), saved)
        with self.assertRaises(RecoveryRequired):
            fields.validate_retirement(dict(entry, format=fields.RETIREMENT_FORMAT))

    def test_v2_inactive_journal_recognition_binds_exact_source_entity_and_payload(self):
        from soundbox.rekordbox_write import _inactive_journal_proof
        case, writer, request = self.fixture()
        writer.apply(request)
        journal = case.database.with_name('master.db-journal')
        journal.write_bytes(b'\0' * 512)
        receipt = writer.root / 'current-result.json'
        record = json.loads(receipt.read_bytes())
        self.assertEqual(record['format'], fields.FORMAT_V2)
        record['inactive_sqlite_journal'] = _inactive_journal_proof(case.database)
        receipt.write_text(json.dumps(record))
        self.assertTrue(_owned_inactive_journal(case.database, writer.root, '123'))
        self.assertFalse(_owned_inactive_journal(case.database, writer.root, '456'))
        for changes in ({'format': 'unknown-v2'}, {'source_file_id': [0, 0]}, {'outcome': 'pending'}):
            receipt.write_text(json.dumps({**record, **changes}))
            self.assertFalse(_owned_inactive_journal(case.database, writer.root, '123'))
        receipt.write_text(json.dumps(record))
        journal.write_bytes(b'\0' * 513)
        self.assertFalse(_owned_inactive_journal(case.database, writer.root, '123'))

    def test_new_noop_assertions_keep_explicit_profile_and_fresh_envelope(self):
        case, _writer, request = self.fixture()
        assertion = dict(field='hot_cue_auto_load', profile=analysed.PROFILE,
                         expected='on', raw_expected='on', value='on', catalog=None)
        fields._assertion_shapes([assertion])
        connection = _connect(case.database, readonly=True)
        try:
            fields._assert_observations(connection, request, [assertion])
        finally:
            connection.close()
        with self.assertRaises(WriteProofError):
            fields._assertion_shapes([{**assertion, 'profile': pilot.HOT_CUE_AUTO_LOAD_FIELD_PROFILE}])
        case.mutate("UPDATE djmdContent SET ServiceID=1 WHERE ID='1'")
        connection = _connect(case.database, readonly=True)
        try:
            with self.assertRaises(WriteProofError):
                fields._assert_observations(connection, request, [assertion])
        finally:
            connection.close()

    def test_profile_readback_observer_is_bounded_readonly_and_refuses_mismatch_or_recovery(self):
        case, writer, request = self.fixture()
        before = case.state()
        selected = dict(ID='1', UUID=request['track_uuid'], FolderPath=request['path'],
                        HotCueAutoLoad='on', ReleaseYear=0)
        observed = writer.observe_profile_eligibility('1', request['track_uuid'], request['path'],
                                                     selected_raw=selected)
        self.assertEqual(set(observed), set(analysed.ELIGIBILITY_COLUMNS))
        self.assertEqual(observed['Analysed'], 105)
        self.assertEqual(observed['ServiceID'], 0)
        self.assertEqual(case.state(), before)
        self.assertFalse(writer.journal.exists())
        self.assertFalse(list(writer.root.rglob('baseline.db')))
        self.assertFalse(writer._receipt_path(request['operation_id']).exists())
        for values in ({'HotCueAutoLoad': 'ON'}, {'HotCueAutoLoad': 'on', 'ReleaseYear': '0'}):
            with self.subTest(values=values), self.assertRaises((ConflictError, WriteProofError)):
                writer.observe_profile_eligibility('1', request['track_uuid'], request['path'],
                                                   selected_raw={**selected, **values})
        with self.assertRaises((ConflictError, WriteProofError)):
            writer.observe_profile_eligibility('1', 'foreign-uuid', request['path'], selected_raw=selected)
        writer.journal.parent.mkdir(parents=True, exist_ok=True)
        writer.journal.write_bytes(b'pending recovery evidence')
        with self.assertRaises((RecoveryRequired, WriteProofError)):
            writer.observe_profile_eligibility('1', request['track_uuid'], request['path'], selected_raw=selected)
        self.assertEqual(writer.journal.read_bytes(), b'pending recovery evidence')
        self.assertEqual(case.state(), before)

    def test_real_child_process_interruption_keeps_v2_recovery_and_exact_counter(self):
        program = '''import json,os,sys
from dataclasses import asdict
from pathlib import Path
from soundbox import rekordbox_metadata_field_store as f,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:f.APPLICATION_VERSION
store=f.SourceMetadataFieldStore(f.FieldAuthority(**json.loads(sys.argv[1])),Path(sys.argv[2]))
m._fault=lambda phase:os._exit(73) if phase==sys.argv[4] else None
store.apply(json.loads(sys.argv[3]))
raise SystemExit('Expected transaction interruption was not reached')
'''
        for phase in ('before-commit', 'after-commit'):
            with self.subTest(phase=phase):
                case, writer, request = self.fixture()
                result = subprocess.run([sys.executable, '-c', program, json.dumps(asdict(writer.authority)),
                    str(case.root / 'data'), json.dumps(request), phase], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 73, result.stderr)
                self.assertTrue(writer.journal.is_file())
                self.assertEqual(json.loads(writer.journal.read_bytes())['format'], fields.FORMAT_V2)
                fresh = fields.SourceMetadataFieldStore(writer.authority, case.root / 'data')
                self.assertEqual(fresh.recover(), 'committed' if phase == 'after-commit' else 'rolled-back')
                self.assertEqual(fresh.apply(request)['HotCueAutoLoad'], '')
                state = case.state()
                self.assertEqual(fresh.apply(request)['HotCueAutoLoad'], '')
                self.assertEqual(case.state(), state)
                self.assertEqual(case.mutate("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"),
                                 [(383295,)])


class OrdinaryTextStore(unittest.TestCase):
    def fixture(self, field='title', *, prior=False, revision=None):
        case = text_fixture.NativeMetadataStore(); case.setUp(); self.addCleanup(case.doCleanups)
        self.enterContext(mock.patch.object(text_fixture.cues, '_installed_version', return_value=fields.APPLICATION_VERSION))
        case.mutate("UPDATE djmdContent SET Analysed=0,TrackInfoUpdated=?,AlbumID='' WHERE ID='1'", (revision,))
        if prior:
            case.mutate('INSERT INTO djmdArtist VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                ('600', 'Old', None, '00000000-0000-4000-8000-000000000600',
                 0, 0, 0, 0, None, 12, text_fixture.CLOCK, text_fixture.CLOCK))
            case.mutate("UPDATE djmdContent SET ArtistID='600' WHERE ID='1'")
        authority = fields.FieldAuthority(str(case.database), '123', case.schema, field,
                                         legacy.RETIREMENT_PROFILE, accepted=True)
        writer = fields.SourceMetadataFieldStore(authority, case.root / 'data')
        expected = 'Before' if field == 'title' else 'Old' if prior else ''
        raw = 'Before' if field == 'title' else '600' if prior else None
        request = writer.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', field,
            'After' if field == 'title' else 'New', expected, raw_expected=raw)
        return case, writer, request

    def test_text_default_authority_and_own_records_remain_separate_from_legacy_and_pilot(self):
        for name in ('title', 'artist'):
            with self.subTest(field=name):
                case, writer, request = self.fixture(name)
                with self.assertRaises(WriteProofError):fields.SourceMetadataFieldStore(replace(writer.authority, accepted=False), case.root/'data')
                for profile in (legacy.PROFILE, legacy.UNICODE_PROFILE, legacy.ALBUM_PROFILE):
                    with self.assertRaises(WriteProofError):replace(writer.authority, profile=profile)
                for constructor in (legacy.SourceMetadataStore, pilot.SourceMetadataPilotStore):
                    with self.assertRaises(WriteProofError):constructor(writer.authority, case.root/'data')
                writer.apply(request)
                record = json.loads(writer._receipt_path(request['operation_id']).read_bytes())
                self.assertEqual((record['format'], record['profile']), (fields.FORMAT, legacy.RETIREMENT_PROFILE))
                for foreign in (legacy.FORMAT, legacy.ACK_FORMAT, pilot.FORMAT):
                    altered = {**record, 'format': foreign}
                    writer._receipt_path(request['operation_id']).write_text(json.dumps(altered))
                    with self.assertRaises(RecoveryRequired):writer.apply(request)

    def test_desktop_field_requires_manifest_before_first_sql_write(self):
        case, store, request = self.fixture()
        before = case.state()
        writer = fields.SourceMetadataFieldStore(store.authority, case.root / 'data', require_queue=True)
        with self.assertRaisesRegex(RecoveryRequired, 'queue is unavailable'):
            writer.apply(request)
        self.assertEqual(case.state(), before)
        self.assertFalse(writer.journal.exists())
        self.assertFalse(list(writer.root.rglob('*.db')))

    def test_mixed_captures_before_first_sql_apply_preserve_exact_frozen_text_and_other_rows(self):
        case, title, title_request = self.fixture(revision='2')
        artist = fields.SourceMetadataFieldStore(replace(title.authority, field='artist'), case.root/'data')
        artist_request = artist.capture_request('1', text_fixture.UUID, '/synthetic/song.wav',
            'artist', 'New', '', raw_expected=None)
        case.mutate("UPDATE djmdContent SET ReleaseYear=0 WHERE ID='1'")
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year',
            profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        year_request = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav',
            'year', 2026, 0, raw_expected=0)
        before = case.state(); xml = title.xml.read_bytes()
        self.assertEqual(title.root, artist.root)
        self.assertEqual(title_request['raw_expected'], 'Before'); self.assertIsNone(artist_request['raw_expected'])
        title.apply(title_request); artist.apply(artist_request); saved = year.apply(year_request)
        self.assertEqual((saved['Title'], saved['ArtistID'], saved['TrackInfoUpdated']),
                         ('After', artist_request['artist_seed']['ID'], '5'))
        self.assertEqual(saved['ReleaseYear'], 2026)
        after = case.state()
        self.assertEqual({key for key in before['tables'] if before['tables'][key] != after['tables'][key]},
                         {'djmdContent', 'djmdArtist', 'agentRegistry'})
        self.assertEqual(before['schema'], after['schema']); self.assertEqual(before['metadata'], after['metadata'])
        self.assertEqual(title.xml.read_bytes(), xml)
        for writer, request in ((title, title_request), (artist, artist_request), (year, year_request)):
            with mock.patch.object(writer, '_apply_rows', side_effect=AssertionError('replay wrote SQL')):
                writer.apply(writer.retry_request(request))
            entry = writer.retirement_entry(request)
            repository = StateRepository(case.root / request['field'] / 'library.json'); repository.load()
            path = ('settings', 'ack'); repository.save({'settings': {'ack': entry}})
            proof = repository.verify_selected_values({path: entry})
            fields.retire_acknowledged_receipt(case.root/'data', entry, repository=repository,
                verification=proof, acknowledgement_path=path)
            writer.apply(request)
        self.assertEqual(case.state(), after)

    def test_artist_replacement_local_exclusive_identity_and_raw_null_empty_id_are_distinct(self):
        case, writer, request = self.fixture('artist', prior=True)
        self.assertEqual(request['raw_expected'], '600')
        self.assertEqual(set(request['artist_pins']), {'600', request['artist_seed']['ID']})
        writer.apply(request)
        self.assertEqual(case.mutate("SELECT ID FROM djmdArtist WHERE ID='600'"), [])
        for raw in (None, ''):
            case, writer, request = self.fixture('artist')
            case.mutate('UPDATE djmdContent SET ArtistID=? WHERE ID=?', (raw, '1'))
            request = writer.capture_request('1', text_fixture.UUID, '/synthetic/song.wav',
                'artist', 'New', '', raw_expected=raw)
            other = '' if raw is None else None
            with self.assertRaises(ConflictError):writer.apply({**request, 'raw_expected': other})
            writer.apply(request)

    def test_null_first_revision_does_not_broaden_scalar_capture_in_mixed_save(self):
        case, title, request = self.fixture()
        case.mutate("UPDATE djmdContent SET ReleaseYear=0 WHERE ID='1'")
        before = case.state()
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year',
            profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        with self.assertRaises(WriteProofError):
            year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0, raw_expected=0)
        self.assertEqual(case.state(), before)
        self.assertFalse(title._receipt_path(request['operation_id']).exists())
        self.assertFalse(title.journal.exists())

    def test_exact_projected_text_prefix_admits_null_revision_scalar_without_applying_other_fields(self):
        case, title, first = self.fixture()
        case.mutate("UPDATE djmdContent SET ReleaseYear=0 WHERE ID='1'")
        artist = fields.SourceMetadataFieldStore(replace(title.authority, field='artist'), case.root/'data')
        second = artist.capture_request('1', text_fixture.UUID, '/synthetic/song.wav',
            'artist', 'New', '', raw_expected=None, preceding=[first])
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        third = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav',
            'year', 2026, 0, raw_expected=0, preceding=[first, second])
        before = case.state()
        self.assertEqual(case.mutate("SELECT TrackInfoUpdated,ArtistID,ReleaseYear FROM djmdContent WHERE ID='1'"), [(None, None, 0)])
        saved = title.apply(first, following=[second, third])
        self.assertEqual((saved['TrackInfoUpdated'], saved['ArtistID'], saved['ReleaseYear']), ('1', None, 0))
        self.assertEqual(case.mutate('SELECT ID FROM djmdArtist'), [])
        artist.apply(second, following=[third]); saved = year.apply(third)
        self.assertEqual((saved['TrackInfoUpdated'], saved['ArtistID'], saved['ReleaseYear']),
                         ('3', second['artist_seed']['ID'], 2026))
        self.assertEqual(before['schema'], case.state()['schema'])

    def test_total_counter_budget_refuses_before_first_source_write_even_when_fields_individually_valid(self):
        case, title, unused = self.fixture(revision='2')
        case.mutate("UPDATE djmdContent SET ReleaseYear=0,Commnt='' WHERE ID='1'")
        case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'", (2**31-4,))
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        comments = fields.SourceMetadataFieldStore(replace(title.authority, field='comments', profile=pilot.COMMENTS_FIELD_PROFILE), case.root/'data')
        first = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0, raw_expected=0)
        last = comments.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'comments', 'Text', '', raw_expected='')
        before = case.state()
        with self.assertRaises(WriteProofError):
            comments.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'comments', 'Text', '',
                                     raw_expected='', preceding=[first])
        with self.assertRaises(WriteProofError):year.apply(first, following=[last])
        self.assertEqual(case.state(), before)
        self.assertFalse(year.journal.exists()); self.assertFalse(list(year.root.rglob('baseline.db')))
        self.assertFalse(year._receipt_path(first['operation_id']).exists())
        case.mutate("UPDATE agentRegistry SET int_1=41 WHERE registry_id='localUpdateCount'")
        case.mutate("UPDATE djmdContent SET TrackInfoUpdated=? WHERE ID='1'", (str(2**31-2),))
        first = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0, raw_expected=0)
        last = comments.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'comments', 'Text', '', raw_expected='')
        before = case.state()
        with self.assertRaises(WriteProofError):year.apply(first, following=[last])
        self.assertEqual(case.state(), before)
        self.assertFalse(year.journal.exists()); self.assertFalse(list(year.root.rglob('baseline.db')))

    def test_bad_late_request_and_unproved_dependency_combinations_refuse_current_write(self):
        case, title, first = self.fixture(revision='2')
        case.mutate("UPDATE djmdContent SET ReleaseYear=0 WHERE ID='1'")
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        last = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0, raw_expected=0)
        before = case.state()
        for changed in ({'raw_expected': 0.0}, {'track_id': '2'}, {'operation_id': first['operation_id']}):
            with self.subTest(changed=changed), mock.patch.object(title.lease, '_connect') as connection:
                with self.assertRaises(WriteProofError):title.apply(first, following=[{**last, **changed}])
                connection.assert_not_called()
        with self.assertRaises(WriteProofError):title.apply(first, following=[first])
        with self.assertRaises(ConflictError):title.apply(first, following=[{**last, 'raw_expected': 2025, 'expected': 2025}])
        self.assertEqual(case.state(), before); self.assertFalse(title.journal.exists())
        with mock.patch.object(year.lease, '_connect') as connection:
            with self.assertRaises(WriteProofError):year.apply(first, following=[last])
            connection.assert_not_called()
        artist = fields.SourceMetadataFieldStore(replace(title.authority, field='artist'), case.root/'data')
        artist_request = artist.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'artist', 'New', '', raw_expected=None)
        other = album_fixture.AlbumPilot(); other.setUp(); self.addCleanup(other.doCleanups)
        album_request = {**other.prepare(0), 'path': '/synthetic/song.wav', 'raw_expected': ''}
        fields.validate_request(album_request)
        with mock.patch.object(artist.lease, '_connect') as connection:
            with self.assertRaises(WriteProofError):artist.apply(artist_request, following=[album_request])
            connection.assert_not_called()

    def test_pure_sequence_requires_same_observation_and_keeps_related_snapshots_separate(self):
        case, title, first = self.fixture(revision='2')
        artist = fields.SourceMetadataFieldStore(replace(title.authority, field='artist'), case.root/'data')
        last = artist.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'artist', 'New', '', raw_expected=None)
        connection = _connect(case.database, readonly=True)
        try:snapshots = [fields._snapshot(connection, request) for request in (first, last)]
        finally:connection.close()
        before = deepcopy(snapshots)
        plans = fields.plan_sequence(snapshots, [first, last])
        self.assertEqual(snapshots, before)
        self.assertEqual(plans[-1][1]['target']['Title'], 'After')
        self.assertEqual(plans[-1][1]['artists'][0]['ID'], last['artist_seed']['ID'])
        snapshots[-1]['counter']['int_1'] += 1
        with self.assertRaises(ConflictError):fields.plan_sequence(snapshots, [first, last])

    def test_late_noop_raw_assertion_refuses_capture_and_any_earlier_source_sql(self):
        case, title, unused = self.fixture(revision='2')
        case.mutate("UPDATE djmdContent SET ReleaseYear=0,Rating=3 WHERE ID='1'")
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        assertion = dict(field='rating', raw_expected=3, expected=3, value=3, catalog=None)
        request = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0,
            raw_expected=0, assertions=[assertion])
        case.mutate("UPDATE djmdContent SET Rating=4 WHERE ID='1'"); before = case.state()
        with self.assertRaises(ConflictError):
            year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0,
                raw_expected=0, assertions=[assertion])
        with self.assertRaises(ConflictError):year.apply(request, assertions=[assertion])
        self.assertEqual(case.state(), before)
        self.assertFalse(year.journal.exists()); self.assertFalse(list(year.root.rglob('baseline.db')))
        self.assertFalse(year._receipt_path(request['operation_id']).exists())

    def test_text_noop_assertions_require_no_seed_and_cannot_grant_text_write_authority(self):
        case, title, unused = self.fixture(revision='2')
        case.mutate("UPDATE djmdContent SET ReleaseYear=0,Title='' WHERE ID='1'")
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        assertions = [dict(field='title', raw_expected='', expected='', value='', catalog=None),
                      dict(field='artist', raw_expected=None, expected='', value='', catalog=None)]
        request = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0,
            raw_expected=0, assertions=assertions)
        with self.assertRaises(ConflictError):
            year.apply(request, assertions=[{**assertions[1], 'raw_expected': ''}])
        before = case.state(); saved = year.apply(request, assertions=assertions)
        self.assertEqual((saved['Title'], saved['ArtistID'], saved['ReleaseYear']), ('', None, 2026))
        self.assertEqual(case.mutate('SELECT * FROM djmdArtist'), [])
        after = case.state()
        self.assertEqual({name for name in before['tables'] if before['tables'][name] != after['tables'][name]},
                         {'djmdContent', 'agentRegistry'})
        for changed in ({'value': 'New'}, {'catalog': []}):
            assertion = {**assertions[1], **changed}
            with mock.patch.object(year.lease, '_connect') as connection:
                with self.assertRaises(WriteProofError):year.apply(request, assertions=[assertion])
                connection.assert_not_called()
        with self.assertRaises(WriteProofError):
            year.apply(request, assertions=[dict(field='year',raw_expected=0,expected=0,value=0,catalog=None)])

    def test_related_noop_name_drift_and_null_identity_are_exact_observation_assertions(self):
        case, title, unused = self.fixture('title', prior=True, revision='2')
        case.mutate("UPDATE djmdContent SET ReleaseYear=0 WHERE ID='1'")
        year = fields.SourceMetadataFieldStore(replace(title.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        assertion = dict(field='artist',raw_expected='600',expected='Old',value='Old',catalog=None)
        request = year.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'year', 2026, 0,
            raw_expected=0, assertions=[assertion])
        case.mutate("UPDATE djmdArtist SET Name='Changed' WHERE ID='600'"); before = case.state()
        with self.assertRaises(ConflictError):year.apply(request, assertions=[assertion])
        self.assertEqual(case.state(), before); self.assertFalse(year.journal.exists())

    def test_completed_artist_uuid_assertion_refuses_same_id_and_name_replacement_before_later_sql(self):
        case, artist, first = self.fixture('artist')
        case.mutate("UPDATE djmdContent SET ReleaseYear=0 WHERE ID='1'")
        saved = artist.apply(first)
        year = fields.SourceMetadataFieldStore(replace(artist.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.root/'data')
        assertion = dict(field='artist',raw_expected=saved['ArtistID'],expected='New',value='New',catalog=None,
                         related_uuid=first['artist_seed']['UUID'])
        request = year.capture_request('1',text_fixture.UUID,'/synthetic/song.wav','year',2026,0,
            raw_expected=0,assertions=[assertion])
        case.mutate('UPDATE djmdArtist SET UUID=? WHERE ID=?',('00000000-0000-4000-8000-000000000999',saved['ArtistID']))
        before = case.state()
        with self.assertRaises(ConflictError):year.apply(request,assertions=[assertion])
        self.assertEqual(case.state(),before); self.assertFalse(year.journal.exists())
        for change in ({'field':'year','raw_expected':0,'expected':0,'value':0}, {'related_uuid':False},
                       {'raw_expected':None,'expected':'','value':''}):
            with mock.patch.object(year.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):year.apply(request,assertions=[{**assertion,**change}])
                connection.assert_not_called()

    def test_text_unmeasured_values_actor_roles_and_source_states_refuse_without_sql(self):
        for sql in ("UPDATE djmdContent SET Analysed=105 WHERE ID='1'",
                    "UPDATE djmdContent SET rb_local_synced=1 WHERE ID='1'",
                    "UPDATE djmdContent SET rb_data_status=257 WHERE ID='1'",
                    "UPDATE djmdContent SET AlbumID='1' WHERE ID='1'",
                    "UPDATE djmdArtist SET rb_local_synced=1 WHERE ID='600'",
                    "UPDATE djmdContent SET OrgArtistID='600' WHERE ID='1'"):
            with self.subTest(sql=sql):
                case, writer, request = self.fixture('artist', prior=True); case.mutate(sql); before = case.state()
                with self.assertRaises(WriteProofError):writer.apply(request)
                self.assertEqual(case.state(), before); self.assertFalse(writer.journal.exists())
        case, writer, request = self.fixture('artist')
        before = case.state()
        for change in ({'value': ''}, {'value': 'é'}, {'value': 'New\n'}, {'raw_expected': 0},
                       {'raw_expected': False}, {'expected': None}, {'retirement_clock': request['timestamp']},
                       {'artist_seed': None}):
            with self.subTest(change=change), mock.patch.object(writer.lease, '_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply({**request, **change})
                connection.assert_not_called()
        with self.assertRaises(WriteProofError):
            writer.capture_request('1', text_fixture.UUID, '/synthetic/song.wav', 'artist', 'New', '')
        self.assertEqual(case.state(), before)
        case, writer, request = self.fixture('title')
        for raw in (None, 1, 1.0, False, ''):
            with self.subTest(raw=raw), self.assertRaises(WriteProofError):
                fields.validate_request({**request, 'raw_expected': raw})
        case, writer, request = self.fixture('artist', prior=True)
        case.mutate('INSERT INTO djmdArtist VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            ('601', 'New', None, '00000000-0000-4000-8000-000000000601',
             0, 0, 0, 0, None, 12, text_fixture.CLOCK, text_fixture.CLOCK))
        before = case.state()
        with self.assertRaises(WriteProofError):writer.apply(request)
        self.assertEqual(case.state(), before)

    def test_actual_text_process_crash_prefixes_recover_and_replay_same_frozen_request(self):
        script = '''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_metadata_field_store as f,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:f.APPLICATION_VERSION
w=f.SourceMetadataFieldStore(f.FieldAuthority(**json.loads(sys.argv[1])),Path(sys.argv[2]))
m._fault=lambda phase:os._exit(73) if phase==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        for name in ('title', 'artist'):
            for phase in ('journal-ready', 'before-commit', 'after-commit'):
                with self.subTest(field=name, phase=phase):
                    case, writer, request = self.fixture(name, prior=name == 'artist')
                    result = subprocess.run([sys.executable, '-c', script, json.dumps(asdict(writer.authority)),
                        str(case.root/'data'), json.dumps(request), phase], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 73, result.stderr)
                    fresh = fields.SourceMetadataFieldStore(writer.authority, case.root/'data')
                    self.assertEqual(fresh.recover(), 'committed' if phase == 'after-commit' else 'rolled-back')
                    saved = fresh.apply(request); after = case.state()
                    self.assertEqual(fresh.apply(fresh.retry_request(request)), saved)
                    self.assertEqual(case.state(), after)


class OrdinaryFieldStore(unittest.TestCase):
    def fixture(self, name, *, album_replacement=False):
        case = _FIXTURES[name](); case.setUp(); self.addCleanup(case.doCleanups)
        request = case.prepare(int(album_replacement)) if name == 'album' else case.request()
        column = metadata_fields.field_contract(name).column
        raw = case.case.mutate('SELECT "' + column + '" FROM djmdContent WHERE ID=?', ('1',))[0][0]
        schema = case.schema if hasattr(case, 'schema') else case.case.schema
        authority = fields.FieldAuthority(str(case.database), '123', schema, name,
            fields.profile_for(name), accepted=True)
        writer = fields.SourceMetadataFieldStore(authority, case.data)
        request = {**request, 'raw_expected': raw}
        if name in ('key', 'color'):
            connection = _connect(case.database, readonly=True)
            try:request['catalog_expected'] = fields.protocol_for(name).snapshot(connection, fields._inner(request))['catalog']
            finally:connection.close()
        return case, writer, request

    def capture(self, writer, request):
        return writer.capture_request(request['track_id'], request['track_uuid'], request['path'],
            request['field'], request['value'], request['expected'], raw_expected=request['raw_expected'],
            operation_id=request['operation_id'])

    def repository(self, case, entry):
        repository = StateRepository(case.root / 'canonical/library.json'); repository.load()
        path = ('settings', 'field_ack')
        repository.save({'settings': {'field_ack': entry}})
        proof = repository.verify_selected_values({path: entry})
        return repository, proof, path

    def compact(self, case, writer, request):
        entry = writer.retirement_entry(request)
        repository, proof, path = self.repository(case, entry)
        fields.retire_acknowledged_receipt(case.data, entry, repository=repository,
            verification=proof, acknowledgement_path=path)
        return entry

    def test_default_off_and_cross_domain_authorities_refuse_before_source_connection(self):
        case, writer, request = self.fixture('year')
        with self.assertRaises(WriteProofError):
            fields.SourceMetadataFieldStore(replace(writer.authority, accepted=False), case.data)
        for constructor in (legacy.SourceMetadataStore, pilot.SourceMetadataPilotStore,
                            fields.SourceMetadataFieldStore):
            other = writer.authority if constructor is not fields.SourceMetadataFieldStore else case.case.authority
            with self.subTest(constructor=constructor), self.assertRaises(WriteProofError):
                constructor(other, case.data)
        for changes in ({'field': 'title'}, {'profile': pilot.RATING_FIELD_PROFILE},
                        {'application_version': '7.0.0'}, {'application_version': '6.8'}, {'accepted': 1}):
            with self.subTest(changes=changes), self.assertRaises(WriteProofError):
                replace(writer.authority, **changes)
        authority_path = case.root / 'authority.json'
        authority_path.write_text(json.dumps(asdict(writer.authority)))
        self.assertIsNone(legacy.load_authority(authority_path, case.database, '123'))
        with mock.patch.object(writer.lease, '_connect') as connection:
            for change in ({'field': 'rating'}, {'library_id': '456'}, {'raw_expected': '0'},
                           {'raw_expected': False}, {'value': True}):
                with self.subTest(change=change), self.assertRaises(WriteProofError):
                    writer.apply({**request, **change})
            connection.assert_not_called()

    def test_all_twelve_captures_plan_apply_replay_and_compact_with_exact_raw_identity(self):
        for name in _FIXTURES:
            with self.subTest(field=name):
                case, writer, reference = self.fixture(name)
                before = case.case.state(); audio = case.audio.read_bytes(); xml = writer.xml.read_bytes()
                unselected = case.case.mutate("SELECT * FROM djmdContent WHERE ID='2'")
                request = self.capture(writer, reference)
                self.assertEqual(case.case.state(), before)
                self.assertIs(type(request['raw_expected']), type(reference['raw_expected']))
                self.assertEqual(request['raw_expected'], reference['raw_expected'])
                fields.validate_request(request, field=name, profile=writer.authority.profile)
                connection = _connect(case.database, readonly=True)
                try:
                    snapshot = writer._snapshot_for(connection, request)
                    changes, planned = writer._plan_for(snapshot, request, profile=writer.authority.profile)
                finally:connection.close()
                self.assertTrue(changes)
                self.assertEqual(writer.root, case.case.writer.root)
                self.assertEqual(writer.apply(request), planned['target'])
                saved = case.case.state()
                allowed = {'djmdContent', 'agentRegistry'}
                if name in ('album', 'genre', 'label'):allowed.add('djmd' + name.title())
                self.assertEqual({table for table in before['tables'] if before['tables'][table] != saved['tables'][table]}, allowed)
                self.assertEqual(before['schema'], saved['schema'])
                self.assertEqual(before['metadata'], saved['metadata'])
                self.assertEqual(case.case.mutate("SELECT * FROM djmdContent WHERE ID='2'"), unselected)
                with mock.patch.object(writer, '_apply_rows', side_effect=AssertionError('No duplicate SQL')):
                    self.assertEqual(writer.apply(writer.retry_request(request)), planned['target'])
                self.assertEqual(case.case.state(), saved)
                entry = self.compact(case, writer, request)
                record = json.loads(writer._receipt_path(request['operation_id']).read_bytes())
                self.assertEqual(record['format'], fields.ACK_FORMAT)
                self.assertEqual(record['request_sha256'], _digest(request))
                self.assertNotIn('before', record)
                if name in ('key', 'color'):
                    self.assertEqual(record['identity']['catalog'], planned['catalog'])
                if name in ('album', 'genre', 'label'):
                    self.assertEqual(record['identity']['related']['ID'], planned['target'][metadata_fields.field_contract(name).column])
                with mock.patch.object(writer, '_apply_rows', side_effect=AssertionError('ACK replay wrote SQL')):
                    self.assertEqual(writer.apply(writer.retry_request(request)), planned['target'])
                self.assertEqual(case.case.state(), saved)
                self.assertEqual(writer.retirement_entry(request), entry)
                self.assertEqual(writer.xml.read_bytes(), xml)
                self.assertEqual(case.audio.read_bytes(), audio)
                self.assertFalse(writer.journal.exists())

    def test_related_replacement_capture_binds_raw_id_and_exact_old_uuid(self):
        for name in ('album', 'genre', 'label'):
            with self.subTest(field=name):
                case, writer, original = self.fixture(name, album_replacement=True)
                audio = case.audio.read_bytes()
                request = self.capture(writer, original)
                self.assertEqual(request[name + '_pins'][request['raw_expected']], original[name + '_pins'][original['raw_expected']])
                writer.apply(request); self.compact(case, writer, request)
                writer.apply(request)
                self.assertEqual(case.audio.read_bytes(), audio)

    def test_album_then_legacy_v3_artist_is_not_a_proved_mixed_transition(self):
        case, writer, album_request = self.fixture('album')
        before = case.case.state()
        seed = legacy.new_artist_seed()
        artist_request = legacy.request_for('123', '1', album_request['track_uuid'], album_request['path'],
            'artist', 'New artist', '', artist_seed=seed, artist_pins={seed['ID']: seed['UUID']})
        connection = _connect(case.database, readonly=True)
        try:
            album_before = writer._snapshot_for(connection, album_request)
            artist_before = legacy._snapshot(connection, artist_request)
        finally:connection.close()
        album_changes, album_after = writer._plan_for(album_before, album_request, profile=writer.authority.profile)
        artist_changes, _ = legacy._plan(artist_before, artist_request, profile=legacy.UNICODE_PROFILE)
        self.assertTrue(album_changes); self.assertTrue(artist_changes)
        # Both independent initial-state captures are valid. Album's transition
        # changes the later Artist profile's eligibility, before any native SQL.
        after_album = {**artist_before, 'target': album_after['target'], 'counter': album_after['counter']}
        with self.assertRaises(WriteProofError):
            legacy._plan(after_album, artist_request, profile=legacy.UNICODE_PROFILE)
        self.assertEqual(case.case.state(), before)

    def test_capture_requires_explicit_exact_predecessors_and_preserves_empty_switch(self):
        for name in ('year', 'hot_cue_auto_load', 'album', 'label'):
            with self.subTest(field=name):
                case, writer, request = self.fixture(name)
                with self.assertRaises(WriteProofError):
                    writer.capture_request('1', request['track_uuid'], request['path'], name, request['value'])
                if name in ('album', 'label'):
                    with self.assertRaises(WriteProofError):
                        writer.capture_request('1', request['track_uuid'], request['path'], name,
                                               request['value'], request['expected'])
                captured = self.capture(writer, request)
                if name == 'hot_cue_auto_load':
                    self.assertIs(type(captured['expected']), str)
                    self.assertEqual((captured['raw_expected'], captured['value']), ('on', ''))
                    case.case.mutate("UPDATE djmdContent SET HotCueAutoLoad='' WHERE ID='1'")
                    reverse = {**request, 'expected': '', 'raw_expected': '', 'value': 'on'}
                    with mock.patch.object(writer.lease, '_connect') as connection:
                        with self.assertRaises(WriteProofError):self.capture(writer, reverse)
                        with self.assertRaises(WriteProofError):writer.apply(reverse)
                        connection.assert_not_called()
                with self.assertRaises(WriteProofError):
                    writer.capture_request('not-an-id', request['track_uuid'], request['path'], name,
                        request['value'], request['expected'], raw_expected=request['raw_expected'])
                with mock.patch.object(writer.lease, '_connect') as connection:
                    for kwargs in ({'operation_id': ''}, {'operation_id': False}, {'now': False}):
                        with self.subTest(kwargs=kwargs), self.assertRaises(WriteProofError):
                            writer.capture_request('1', request['track_uuid'], request['path'], name,
                                request['value'], request['expected'], raw_expected=request['raw_expected'], **kwargs)
                    connection.assert_not_called()

    def test_analysed_native_checkbox_reference_cannot_borrow_bare_field_authority(self):
        reference = json.loads((Path(__file__).parent / 'fixtures' /
            'native-hot-cue-auto-load-analysed-688.json').read_bytes())
        for transition in reference['cases']:
            with self.subTest(value=transition['target_after']['HotCueAutoLoad']):
                case, writer, request = self.fixture('hot_cue_auto_load')
                columns = list(transition['target_before'])
                case.case.mutate('UPDATE djmdContent SET ' + ','.join('"'+column+'"=?' for column in columns)
                    + " WHERE ID='1'", tuple(transition['target_before'][column] for column in columns))
                case.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",
                    (transition['counter_before'],))
                request.update(expected=transition['target_before']['HotCueAutoLoad'],
                    raw_expected=transition['target_before']['HotCueAutoLoad'],
                    value=transition['target_after']['HotCueAutoLoad'])
                before = case.case.state()
                with self.assertRaises(WriteProofError):self.capture(writer, request)
                with self.assertRaises(WriteProofError):writer.apply(request)
                self.assertEqual(case.case.state(), before)
                self.assertFalse(writer.journal.exists())
                self.assertFalse(list(writer.root.rglob('baseline.db')))
                self.assertFalse(writer._receipt_path(request['operation_id']).exists())

    def test_ordinary_on_refusal_preserves_historical_scalar_request_and_plan_reconstruction(self):
        from soundbox import rekordbox_scalar_pilot as scalar
        case, writer, request = self.fixture('hot_cue_auto_load')
        case.case.mutate("UPDATE djmdContent SET HotCueAutoLoad='' WHERE ID='1'")
        reverse={**request,'raw_expected':'','expected':'','value':'on'}
        inner=fields._inner(reverse)
        scalar.validate_request(inner)
        connection=_connect(case.database,readonly=True)
        try:snapshot=scalar.snapshot(connection,inner)
        finally:connection.close()
        before=case.case.state()
        changes,after=scalar.plan(snapshot,inner,profile=writer.authority.profile)
        self.assertEqual(after['target']['HotCueAutoLoad'],'on')
        self.assertEqual(after['counter']['int_1'],snapshot['counter']['int_1']+2)
        self.assertEqual(changes[0]['before'],snapshot['target'])
        with self.assertRaises(WriteProofError):fields.validate_request(reverse)
        self.assertEqual(case.case.state(),before)

    def test_retry_never_recaptures_stale_or_changed_requests(self):
        case, writer, request = self.fixture('year')
        captured = self.capture(writer, request); held = deepcopy(captured)
        case.case.mutate("UPDATE djmdContent SET ReleaseYear=2024 WHERE ID='1'")
        before = case.case.state()
        with mock.patch.object(writer, 'capture_request', side_effect=AssertionError('No recapture')):
            with self.assertRaises(ConflictError):writer.retry_request(captured)
        self.assertEqual(captured, held); self.assertEqual(case.case.state(), before)
        self.assertFalse(writer.journal.exists())

    def test_retirement_requires_current_exact_durable_ack_before_compaction(self):
        case, writer, request = self.fixture('rating'); writer.apply(request)
        entry = writer.retirement_entry(request); path = writer._receipt_path(request['operation_id'])
        original = path.read_bytes()
        repository = StateRepository(case.root / 'canonical/library.json'); repository.load()
        repository.save({'settings': {'other': 'saved'}})
        unrelated = repository.verify_selected_values({('settings', 'other'): 'saved'})
        with self.assertRaises(StateChangedError):
            fields.retire_acknowledged_receipt(case.data, entry, repository=repository,
                verification=unrelated, acknowledgement_path=('settings', 'field_ack'))
        self.assertEqual(path.read_bytes(), original)
        repository.save({'settings': {'field_ack': entry}})
        proof = repository.verify_selected_values({('settings', 'field_ack'): entry})
        repository.save({'settings': {'field_ack': entry, 'newer': True}})
        with self.assertRaises(RecoveryRequired):
            fields.retire_acknowledged_receipt(case.data, entry, repository=repository,
                verification=proof, acknowledgement_path=('settings', 'field_ack'))
        self.assertEqual(path.read_bytes(), original)
        fresh = repository.verify_selected_values({('settings', 'field_ack'): entry})
        fields.retire_acknowledged_receipt(case.data, entry, repository=repository,
            verification=fresh, acknowledgement_path=('settings', 'field_ack'))
        with self.assertRaises(RecoveryRequired):legacy.validate_retirement(entry)
        self.assertEqual(json.loads(path.read_bytes())['format'], fields.ACK_FORMAT)

    def test_compact_and_full_replay_refuse_changed_catalog_and_related_rows(self):
        for name in ('key', 'color', 'album', 'genre', 'label'):
            for compact in (False, True):
                with self.subTest(field=name, compact=compact):
                    case, writer, request = self.fixture(name)
                    saved = writer.apply(request)
                    if compact:self.compact(case, writer, request)
                    column = metadata_fields.field_contract(name).column
                    table, caption = {'key': ('djmdKey', 'ScaleName'), 'color': ('djmdColor', 'Commnt'),
                        'album': ('djmdAlbum', 'Name'), 'genre': ('djmdGenre', 'Name'),
                        'label': ('djmdLabel', 'Name')}[name]
                    case.case.mutate('UPDATE ' + table + ' SET ' + caption + '=? WHERE ID=?', ('Changed', saved[column]))
                    before = case.case.state()
                    with self.assertRaises(RecoveryRequired):writer.apply(request)
                    self.assertEqual(case.case.state(), before)

    def test_full_receipt_or_marker_replay_never_equates_float_and_integer_values(self):
        case, writer, request = self.fixture('rating'); writer.apply(request)
        connection = _connect(case.database, readonly=True)
        try:after = writer._snapshot_for(connection, request)
        finally:connection.close()
        current = deepcopy(after); current['target']['Rating'] = float(request['value'])
        self.assertEqual(current['target']['Rating'], request['value'])
        with self.assertRaises(RecoveryRequired):writer._verify_saved_identity(current, after, request)

    def test_recovery_preserves_evidence_when_equal_numbers_change_raw_type(self):
        case, writer, request = self.fixture('rating')
        class Interrupted(BaseException):pass
        def interrupt(phase):
            if phase == 'after-commit':raise Interrupted()
        with mock.patch.object(legacy, '_fault', side_effect=interrupt):
            with self.assertRaises(Interrupted):writer.apply(request)
        original = writer.journal.read_bytes(); record = json.loads(original)
        record['after']['target']['Rating'] = float(record['after']['target']['Rating'])
        writer.journal.write_text(json.dumps(record))
        with mock.patch.object(writer.lease, '_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        self.assertTrue(writer.journal.exists()); writer.journal.write_bytes(original)
        snapshot = writer._snapshot_for
        def drift(connection, held):
            result = snapshot(connection, held)
            if result['target']['Rating'] == held['value']:
                result['target']['Rating'] = float(held['value'])
            return result
        with mock.patch.object(writer, '_snapshot_for', side_effect=drift):
            with self.assertRaises(RecoveryRequired):writer.recover()
        self.assertEqual(writer.journal.read_bytes(), original)
        self.assertEqual(writer.recover(), 'committed')

    def test_full_receipt_request_type_tampering_refuses_replay_retry_and_retirement(self):
        case, writer, request = self.fixture('year'); writer.apply(request)
        path = writer._receipt_path(request['operation_id']); original = path.read_bytes()
        before = case.case.state()
        for key in ('value', 'expected', 'raw_expected'):
            record = json.loads(original)
            record['request'][key] = float(record['request'][key])
            path.write_text(json.dumps(record))
            for action in (writer.apply, writer.retry_request, writer.retirement_entry):
                with self.subTest(key=key, action=action), self.assertRaises(RecoveryRequired):action(request)
            self.assertEqual(case.case.state(), before)
        path.write_bytes(original)

    def test_captured_key_and_color_catalog_rows_cannot_change_before_source_apply(self):
        for name, table, caption in (('key', 'djmdKey', 'ScaleName'), ('color', 'djmdColor', 'Commnt')):
            with self.subTest(field=name):
                case, writer, original = self.fixture(name)
                captured = self.capture(writer, original)
                self.assertEqual(captured['catalog_expected'], original['catalog_expected'])
                case.case.mutate('UPDATE ' + table + ' SET ' + caption + '=? WHERE ID=?',
                                 ('Changed catalog meaning', captured['value']))
                before = case.case.state()
                with self.assertRaises(ConflictError):writer.apply(captured)
                with self.assertRaises(ConflictError):writer.retry_request(captured)
                with self.assertRaises(ConflictError):
                    writer.capture_request('1', captured['track_uuid'], captured['path'], name,
                        captured['value'], captured['expected'], raw_expected=captured['raw_expected'],
                        expected_catalog=captured['catalog_expected'])
                self.assertEqual(case.case.state(), before)
                self.assertFalse(writer.journal.exists()); self.assertFalse(list(writer.root.rglob('baseline.db')))

    def test_late_noop_key_and_color_catalog_assertions_refuse_all_earlier_sql(self):
        for name, table, caption in (('key','djmdKey','ScaleName'), ('color','djmdColor','Commnt')):
            with self.subTest(field=name):
                case, selected, reference = self.fixture(name)
                column = metadata_fields.field_contract(name).column
                case.case.mutate('UPDATE djmdContent SET '+column+'=?,ReleaseYear=0 WHERE ID=?', (reference['value'],'1'))
                year = fields.SourceMetadataFieldStore(replace(selected.authority, field='year', profile=pilot.YEAR_FIELD_PROFILE), case.data)
                assertion = dict(field=name,raw_expected=reference['value'],expected=reference['value'],
                    value=reference['value'],catalog=[row for row in reference['catalog_expected'] if row['ID']==reference['value']])
                request = year.capture_request('1',reference['track_uuid'],reference['path'],'year',2026,0,
                    raw_expected=0,assertions=[assertion])
                case.case.mutate('UPDATE '+table+' SET '+caption+'=? WHERE ID=?', ('Changed meaning',reference['value']))
                before = case.case.state()
                with self.assertRaises(ConflictError):year.apply(request,assertions=[assertion])
                with self.assertRaises(ConflictError):
                    year.capture_request('1',reference['track_uuid'],reference['path'],'year',2026,0,
                        raw_expected=0,assertions=[assertion])
                self.assertEqual(case.case.state(),before)
                self.assertFalse(year.journal.exists()); self.assertFalse(list(year.root.rglob('baseline.db')))

    def test_completed_related_uuid_assertions_refuse_same_id_and_name_replacement_before_later_sql(self):
        for name in ('album','genre','label'):
            with self.subTest(field=name):
                case, writer, first = self.fixture(name)
                case.case.mutate("UPDATE djmdContent SET ReleaseYear=0 WHERE ID='1'")
                saved = writer.apply(first); seed = first[name+'_seed']
                year = fields.SourceMetadataFieldStore(replace(writer.authority,field='year',profile=pilot.YEAR_FIELD_PROFILE),case.data)
                assertion = dict(field=name,raw_expected=saved[metadata_fields.field_contract(name).column],
                    expected=first['value'],value=first['value'],catalog=None,related_uuid=seed['UUID'])
                request = year.capture_request('1',first['track_uuid'],first['path'],'year',2026,0,
                    raw_expected=0,assertions=[assertion])
                case.case.mutate('UPDATE '+fields._RELATED[name][1]+' SET UUID=? WHERE ID=?',
                    ('00000000-0000-4000-8000-000000000999',seed['ID']))
                before = case.case.state()
                with self.assertRaises(ConflictError):year.apply(request,assertions=[assertion])
                with self.assertRaises(ConflictError):
                    year.capture_request('1',first['track_uuid'],first['path'],'year',2026,0,
                        raw_expected=0,assertions=[assertion])
                self.assertEqual(case.case.state(),before); self.assertFalse(year.journal.exists())

    def crash(self, field, phase):
        case, writer, request = self.fixture(field); before = case.case.state()
        script = '''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_metadata_field_store as f,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:f.APPLICATION_VERSION
w=f.SourceMetadataFieldStore(f.FieldAuthority(**json.loads(sys.argv[1])),Path(sys.argv[2]))
m._fault=lambda current:os._exit(73) if current==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        result = subprocess.run([sys.executable, '-c', script, json.dumps(asdict(writer.authority)),
            str(case.data), json.dumps(request), phase], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 73, result.stderr.decode())
        self.assertEqual(writer.recover(), 'committed' if phase == 'after-commit' else 'rolled-back')
        if phase != 'after-commit':self.assertEqual(case.case.state(), before)
        writer.apply(writer.retry_request(request)); saved = case.case.state()
        with mock.patch.object(writer, '_apply_rows', side_effect=AssertionError('Recovery replay wrote SQL')):
            writer.apply(request)
        self.assertEqual(case.case.state(), saved); self.assertFalse(writer.journal.exists())

    def test_real_process_loss_at_each_shared_prefix_for_scalar_and_related(self):
        for name in ('year', 'label'):
            for phase in ('journal-ready', 'before-commit', 'after-commit'):
                with self.subTest(field=name, phase=phase):self.crash(name, phase)

    def test_new_receipt_recognizes_only_its_exact_inactive_sqlite_journal(self):
        case, writer, request = self.fixture('year'); writer.apply(request)
        database_journal = case.database.with_name('master.db-journal')
        database_journal.write_bytes(b'\0' * 512)
        from soundbox.rekordbox_write import _inactive_journal_proof
        receipt = writer.root / 'current-result.json'; record = json.loads(receipt.read_bytes())
        record['inactive_sqlite_journal'] = _inactive_journal_proof(case.database)
        receipt.write_text(json.dumps(record))
        self.assertTrue(_owned_inactive_journal(case.database, writer.root, '123'))
        self.assertEqual(writer.apply(request)['ReleaseYear'], request['value'])
        database_journal.write_bytes(b'\0' * 513)
        self.assertFalse(_owned_inactive_journal(case.database, writer.root, '123'))


class FieldPermissions(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source=self.root/'source/master.db'
        self.authority=fields.FieldAuthority(str(self.source),'123','a'*64,'year',fields.profile_for('year'),True)
        self.path=self.root/fields.authority_filename('year')

    def test_only_complete_explicit_own_format_field_source_library_and_version_permission_loads(self):
        value=asdict(self.authority)
        self.path.write_text(json.dumps(value))
        self.assertEqual(fields.load_authority(self.path,self.source,'123','year'),self.authority)
        invalid=[None,[],{**value,'accepted':False},{**value,'accepted':1},
            {**value,'format':legacy.AUTHORITY_FORMAT},{**value,'format':pilot.FORMAT},
            {**value,'database':str(self.root/'foreign/master.db')},{**value,'library_id':'456'},
            {**value,'application_version':'7.0.0'},{**value,'application_version':'6.8'},
            {**value,'profile':legacy.RETIREMENT_PROFILE},
            {**value,'field':'rating'},{**value,'extra':True}]
        invalid.extend({key:item for key,item in value.items() if key!=missing} for missing in value)
        for data in invalid:
            with self.subTest(data=data):
                self.path.write_text(json.dumps(data))
                self.assertIsNone(fields.load_authority(self.path,self.source,'123','year'))
        for raw in ('{',' '*65537):
            self.path.write_text(raw);self.assertIsNone(fields.load_authority(self.path,self.source,'123','year'))
        for field in ('../year','unknown',None):
            with self.assertRaises(WriteProofError):fields.authority_filename(field)

    def test_older_six_grants_keep_exact_version_format_bytes_and_entity_for_every_record_family(self):
        representatives = {}
        for field, profile in fields.PROFILE_PAIRS:
            authority_format = fields.profile_formats(profile)[2]
            representatives.setdefault(authority_format, (field, profile))
        self.assertEqual(set(representatives), {
            fields.AUTHORITY_FORMAT, fields.AUTHORITY_FORMAT_V2,
            fields.AUTHORITY_FORMAT_V3, fields.AUTHORITY_FORMAT_V4, fields.AUTHORITY_FORMAT_V5})
        for authority_format, (field, profile) in representatives.items():
            with self.subTest(format=authority_format, field=field):
                authority = fields.FieldAuthority(str(self.source), '123', 'a' * 64,
                    field, profile, True, application_version='6.8.7.0303', format=authority_format)
                path = self.root / fields.authority_filename(field, profile=profile)
                original = (json.dumps(asdict(authority), indent=2) + '\n').encode()
                path.write_bytes(original)
                before = path.stat()
                with mock.patch('soundbox.rekordbox_write._connect',
                                side_effect=AssertionError('Permission loading opened native SQL')):
                    loaded = fields.load_authority(path, self.source, '123', field, profile=profile)
                    self.assertEqual(loaded, authority)
                    self.assertEqual(fields.load_current_authority(self.root, self.source,
                        '123', field, profile=profile), authority)
                after = path.stat()
                self.assertEqual((loaded.application_version, loaded.format), ('6.8.7.0303', authority_format))
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual((after.st_dev, after.st_ino, after.st_mtime_ns, after.st_ctime_ns),
                                 (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_ctime_ns))

    def test_prepared_catalog_only_observes_accepted_fields_and_never_creates_or_follows_files(self):
        self.assertEqual(fields.load_authorities(self.root,self.source,'123'),{})
        self.assertFalse(list(self.root.iterdir()))
        self.path.write_text(json.dumps(asdict(self.authority)))
        rating=replace(self.authority,field='rating',profile=fields.profile_for('rating'),accepted=False)
        (self.root/fields.authority_filename('rating')).write_text(json.dumps(asdict(rating)))
        foreign=self.root/'foreign.json';foreign.write_text(json.dumps(asdict(self.authority)))
        linked=self.root/'linked.json';linked.symlink_to(foreign)
        self.assertIsNone(fields.load_authority(linked,self.source,'123','year'))
        before={path.name:path.read_bytes() for path in self.root.iterdir() if not path.is_symlink()}
        self.assertEqual(fields.load_authorities(self.root,self.source,'123'),{'year':self.authority})
        self.assertEqual({path.name:path.read_bytes() for path in self.root.iterdir() if not path.is_symlink()},before)


if __name__ == '__main__':unittest.main()

"""Ordinary related metadata through encrypted native SQL, not planner echoes."""
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
import subprocess
import sys
import unittest
from unittest import mock
from uuid import UUID, uuid4

from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_ordinary_related as related
from soundbox.rekordbox_write import _connect, ConflictError, RecoveryRequired, WriteProofError
from soundbox.state_repository import StateRepository
from tests import test_rekordbox_metadata_field_store as fixtures

_NOW = datetime(2026, 12, 4, 4, 0, 0, tzinfo=timezone.utc)


class OrdinaryRelatedMetadata(unittest.TestCase):
    def fixture(self, field, *, analysed=105, synced=1, shared=False, actor_synced=False,
                nontrivial_album=False):
        helper = fixtures.OrdinaryFieldStore()
        self.addCleanup(helper.doCleanups)
        case, old, reference = helper.fixture(field, album_replacement=True)
        case.case.mutate("UPDATE djmdContent SET Analysed=?,rb_local_synced=?,usn=NULL WHERE ID='1'",
                         (analysed, synced))
        column = related.COLUMNS[field]
        raw = self.row(case, 'djmdContent', '1')[column]
        if shared:
            case.case.mutate('UPDATE djmdContent SET "' + column + '"=? WHERE ID=?', (raw, '2'))
        if actor_synced:
            case.case.mutate('UPDATE "' + related.TABLES[field] + '" SET rb_local_synced=1,usn=? WHERE ID=?',
                             (9007199254740993, raw))
        if nontrivial_album:
            case.case.mutate("UPDATE djmdAlbum SET AlbumArtistID='42',Compilation=1,"
                             "ImagePath='retained art',SearchStr='retained search' WHERE ID=?", (raw,))
        authority = replace(old.authority, profile=related.PROFILE, format=fields.AUTHORITY_FORMAT_V4)
        writer = fields.SourceMetadataFieldStore(authority, case.data)
        return case, writer, reference

    @staticmethod
    def row(case, table, identity, *, key='ID'):
        connection = _connect(case.database, readonly=True)
        try:
            cursor = connection.execute('SELECT * FROM "' + table + '" WHERE "' + key + '"=?', (identity,))
            values = cursor.fetchone()
            return dict(zip((item[0] for item in cursor.description), values)) if values is not None else None
        finally:
            connection.close()

    @staticmethod
    def insert(case, table, row):
        case.case.mutate('INSERT INTO "' + table + '" (' + ','.join('"' + key + '"' for key in row)
            + ') VALUES (' + ','.join('?' for _ in row) + ')', tuple(row.values()))

    def actor(self, case, field, *, name='Existing 音楽', identity='777', deleted=0, synced=1):
        target = self.row(case, 'djmdContent', '1')
        old = self.row(case, related.TABLES[field], target[related.COLUMNS[field]])
        actor = {**old, 'ID': identity, 'UUID': str(uuid4()), 'Name': name,
                 'rb_local_deleted': deleted, 'rb_local_synced': synced,
                 'usn': 9007199254740993 if synced else None}
        self.insert(case, related.TABLES[field], actor)
        return actor

    def capture(self, case, writer, value):
        field = writer.authority.field
        target = self.row(case, 'djmdContent', '1')
        raw = target[related.COLUMNS[field]]
        actor = self.row(case, related.TABLES[field], raw) if not related.empty_raw(field, raw) else None
        return writer.capture_request('1', target['UUID'], target['FolderPath'], field, value,
            actor['Name'] if actor else '', raw_expected=raw, now=_NOW)

    def assert_delta(self, case, before, allowed):
        after = case.case.state()
        self.assertEqual({table for table in before['tables']
                          if before['tables'][table] != after['tables'][table]}, set(allowed))
        self.assertEqual(after['schema'], before['schema'])
        self.assertEqual(after['metadata'], before['metadata'])
        return after

    def apply(self, case, writer, request, *, increment, changes_actor):
        before = case.case.state()
        target = self.row(case, 'djmdContent', '1')
        other = self.row(case, 'djmdContent', '2')
        counter = self.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')
        audio, xml = case.audio.read_bytes(), writer.xml.read_bytes()
        saved = writer.apply(request)
        expected = dict(target, **{related.COLUMNS[writer.authority.field]: request['related_id']},
                        TrackInfoUpdated=str(int(target['TrackInfoUpdated'] or 0) + 1),
                        rb_local_usn=counter['int_1'] + increment, updated_at=request['timestamp'])
        self.assertEqual(saved, expected)
        self.assertEqual(self.row(case, 'djmdContent', '1'), expected)
        self.assertEqual(self.row(case, 'djmdContent', '2'), other)
        self.assertEqual(self.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id'),
                         dict(counter, int_1=counter['int_1'] + increment))
        allowed = {'djmdContent', 'agentRegistry'}
        if changes_actor:
            allowed.add(related.TABLES[writer.authority.field])
        committed = self.assert_delta(case, before, allowed)
        self.assertEqual((case.audio.read_bytes(), writer.xml.read_bytes()), (audio, xml))
        self.assertFalse(case.database.read_bytes().startswith(b'SQLite format 3'))
        cold = fields.SourceMetadataFieldStore(writer.authority, case.data)
        with mock.patch.object(cold, '_apply_rows', side_effect=AssertionError('Replay attempted native SQL')):
            self.assertEqual(cold.apply(cold.retry_request(request)), expected)
        self.assertEqual(case.case.state(), committed)
        return expected

    def test_unicode_creation_supports_normal_analysed_and_synced_targets_without_deleting_shared_actor(self):
        for field in ('album', 'genre', 'label'):
            for analysed, synced in ((0, 0), (0, 1), (105, 0), (105, 1)):
                with self.subTest(field=field, analysed=analysed, synced=synced):
                    case, writer, _ = self.fixture(field, analysed=analysed, synced=synced, shared=True)
                    target = self.row(case, 'djmdContent', '1')
                    old = self.row(case, related.TABLES[field], target[related.COLUMNS[field]])
                    counter = self.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')['int_1']
                    request = self.capture(case, writer, 'New café 音楽')
                    self.assertEqual(request['related_action'], 'create')
                    self.assertEqual(request['format'], related.REQUEST_FORMAT)
                    self.assertEqual(request['profile'], related.PROFILE)
                    self.apply(case, writer, request, increment=4 if field == 'album' else 3,
                               changes_actor=True)
                    self.assertEqual(self.row(case, related.TABLES[field], old['ID']), old)
                    created = self.row(case, related.TABLES[field], request['related_id'])
                    self.assertEqual((created['Name'], created['UUID']),
                                     ('New café 音楽', request['related_pins'][created['ID']]))
                    self.assertEqual(created['rb_local_usn'], counter + (3 if field == 'album' else 1))
                    self.assertEqual((created['rb_local_synced'], created['rb_local_deleted'], created['usn']),
                                     (0, 0, None))

    def test_reuse_preserves_exact_shared_old_and_synced_destination_rows(self):
        for field in ('album', 'genre', 'label'):
            with self.subTest(field=field):
                case, writer, _ = self.fixture(field, shared=True)
                target = self.row(case, 'djmdContent', '1')
                old = self.row(case, related.TABLES[field], target[related.COLUMNS[field]])
                destination = self.actor(case, field)
                request = self.capture(case, writer, destination['Name'])
                self.assertEqual((request['related_action'], request['related_id'], request['related_seed']),
                                 ('reuse', destination['ID'], None))
                self.apply(case, writer, request, increment=2, changes_actor=False)
                self.assertEqual(self.row(case, related.TABLES[field], old['ID']), old)
                self.assertEqual(self.row(case, related.TABLES[field], destination['ID']), destination)

    def test_synced_or_nontrivial_album_predecessor_survives_even_when_exclusive(self):
        for field, actor_synced in (('album', True), ('genre', True), ('label', True), ('album', False)):
            with self.subTest(field=field, synced=actor_synced):
                case, writer, _ = self.fixture(field, actor_synced=actor_synced,
                                               nontrivial_album=field == 'album' and not actor_synced)
                target = self.row(case, 'djmdContent', '1')
                old = self.row(case, related.TABLES[field], target[related.COLUMNS[field]])
                destination = self.actor(case, field)
                request = self.capture(case, writer, destination['Name'])
                self.apply(case, writer, request, increment=2, changes_actor=False)
                self.assertEqual(self.row(case, related.TABLES[field], old['ID']), old)

    def test_clear_uses_literal_field_raw_sentinel_and_retains_shared_predecessor(self):
        for field, sentinel in (('album', ''), ('genre', '0'), ('label', '0')):
            with self.subTest(field=field):
                case, writer, _ = self.fixture(field, shared=True)
                target = self.row(case, 'djmdContent', '1')
                old = self.row(case, related.TABLES[field], target[related.COLUMNS[field]])
                request = self.capture(case, writer, '')
                self.assertEqual((request['related_action'], request['related_id']), ('clear', sentinel))
                self.assertIs(type(request['related_id']), str)
                saved = self.apply(case, writer, request, increment=2, changes_actor=False)
                self.assertEqual(saved[related.COLUMNS[field]], sentinel)
                self.assertEqual(self.row(case, related.TABLES[field], old['ID']), old)

    def test_exclusive_plain_local_actor_cleanup_keeps_field_specific_native_counter_law(self):
        for field in ('album', 'genre', 'label'):
            for action in ('create', 'reuse', 'clear'):
                with self.subTest(field=field, action=action):
                    case, writer, _ = self.fixture(field)
                    old_id = self.row(case, 'djmdContent', '1')[related.COLUMNS[field]]
                    value = '' if action == 'clear' else 'Fresh name'
                    if action == 'reuse':
                        self.actor(case, field, name=value)
                    request = self.capture(case, writer, value)
                    increment = (5 if field == 'album' else 4) if action == 'create' else 3
                    self.apply(case, writer, request, increment=increment, changes_actor=True)
                    self.assertIsNone(self.row(case, related.TABLES[field], old_id))

    def test_missing_null_empty_and_zero_predecessors_are_never_coerced_into_each_other(self):
        for field in ('album', 'genre', 'label'):
            case, writer, _ = self.fixture(field)
            target = self.row(case, 'djmdContent', '1')
            old = self.row(case, related.TABLES[field], target[related.COLUMNS[field]])
            for raw in (None, '', 0, '0', False):
                with self.subTest(field=field, raw=raw):
                    before = case.case.state()
                    with self.assertRaises((ConflictError, WriteProofError)):
                        writer.capture_request('1', target['UUID'], target['FolderPath'], field,
                            'New name', old['Name'], raw_expected=raw, now=_NOW)
                    self.assertEqual(case.case.state(), before)
                    self.assertFalse(writer.journal.exists())

    def test_ambiguous_active_name_refuses_and_deleted_history_is_preserved_during_creation(self):
        for field in ('album', 'genre', 'label'):
            with self.subTest(field=field):
                case, writer, _ = self.fixture(field, shared=True)
                history = self.actor(case, field, name='History name', deleted=1)
                request = self.capture(case, writer, history['Name'])
                self.assertEqual(request['related_action'], 'create')
                self.apply(case, writer, request, increment=4 if field == 'album' else 3,
                           changes_actor=True)
                self.assertEqual(self.row(case, related.TABLES[field], history['ID']), history)
                self.actor(case, field, name='Ambiguous', identity='778')
                self.actor(case, field, name='Ambiguous', identity='779')
                before = case.case.state()
                with self.assertRaises(ConflictError):
                    self.capture(case, writer, 'Ambiguous')
                self.assertEqual(case.case.state(), before)

    def test_null_empty_predecessor_allows_its_own_exact_capture_without_borrowing_other_empty_types(self):
        for field in ('album', 'genre', 'label'):
            with self.subTest(field=field):
                case, writer, _ = self.fixture(field)
                case.case.mutate('UPDATE djmdContent SET "' + related.COLUMNS[field]
                                 + '"=NULL WHERE ID=?', ('1',))
                target = self.row(case, 'djmdContent', '1')
                before = case.case.state()
                for wrong in ('', 0, '0', False):
                    with self.subTest(raw=wrong), self.assertRaises((ConflictError, WriteProofError)):
                        writer.capture_request('1', target['UUID'], target['FolderPath'], field,
                            'From NULL', '', raw_expected=wrong, now=_NOW)
                    self.assertEqual(case.case.state(), before)
                request = self.capture(case, writer, 'From NULL')
                self.assertIsNone(request['raw_expected'])
                self.apply(case, writer, request, increment=4 if field == 'album' else 3,
                           changes_actor=True)

    def test_related_full_row_uuid_or_reference_drift_after_capture_refuses_all_native_sql(self):
        for field in ('album', 'genre', 'label'):
            for drift in ('full-row', 'uuid', 'references'):
                with self.subTest(field=field, drift=drift):
                    case, writer, _ = self.fixture(field)
                    target = self.row(case, 'djmdContent', '1')
                    request = self.capture(case, writer, 'Frozen name')
                    old_id = target[related.COLUMNS[field]]
                    if drift == 'references':
                        case.case.mutate('UPDATE djmdContent SET "' + related.COLUMNS[field]
                                         + '"=? WHERE ID=?', (old_id, '2'))
                    else:
                        column, value = ('UUID', str(uuid4())) if drift == 'uuid' else ('updated_at', 'changed clock')
                        case.case.mutate('UPDATE "' + related.TABLES[field] + '" SET "' + column
                                         + '"=? WHERE ID=?', (value, old_id))
                    before = case.case.state()
                    with mock.patch.object(writer, '_apply_rows', side_effect=AssertionError('Drift reached SQL')):
                        with self.assertRaises(ConflictError):
                            writer.apply(request)
                    self.assertEqual(case.case.state(), before)
                    self.assertFalse(writer.journal.exists())

    def test_seed_id_uuid_and_dangling_reference_collisions_refuse_before_source_mutation(self):
        for field in ('album', 'genre', 'label'):
            for collision in ('id', 'uuid', 'dangling-reference'):
                with self.subTest(field=field, collision=collision):
                    case, writer, _ = self.fixture(field)
                    target = self.row(case, 'djmdContent', '1')
                    old = self.row(case, related.TABLES[field], target[related.COLUMNS[field]])
                    identity = '777'
                    uuid = str(uuid4())
                    if collision == 'id':
                        self.actor(case, field, identity=identity)
                    elif collision == 'uuid':
                        uuid = old['UUID']
                    else:
                        case.case.mutate('UPDATE djmdContent SET "' + related.COLUMNS[field]
                                         + '"=? WHERE ID=?', (identity, '2'))
                    before = case.case.state()
                    with mock.patch.object(fields.secrets, 'randbelow', return_value=int(identity) - 1), \
                            mock.patch.object(fields, 'uuid4', return_value=UUID(uuid)):
                        with self.assertRaises((ConflictError, WriteProofError)):
                            self.capture(case, writer, 'New collision name')
                    self.assertEqual(case.case.state(), before)
                    self.assertFalse(writer.journal.exists())

    def test_changed_seed_or_profile_framing_is_rejected_before_database_connection(self):
        for field in ('album', 'genre', 'label'):
            case, writer, _ = self.fixture(field)
            request = self.capture(case, writer, 'New bounded name')
            variants = [dict(request, profile=fields.profile_for(field)),
                        {key: value for key, value in request.items() if key not in ('format', 'profile')}]
            for key, value in (('ID', '999'), ('UUID', str(uuid4())),
                               ('created_at', '2026-12-05 00:00:00.000 +00:00')):
                changed = deepcopy(request)
                changed['related_seed'][key] = value
                variants.append(changed)
            before = case.case.state()
            with mock.patch.object(writer.lease, '_connect', side_effect=AssertionError('Bad frame reached SQL')):
                for changed in variants:
                    with self.subTest(field=field, changed=changed):
                        with self.assertRaises(WriteProofError):
                            writer.apply(changed)
            self.assertEqual(case.case.state(), before)

    def test_full_and_compacted_replay_require_current_related_profile_eligibility(self):
        for field in ('album', 'genre', 'label'):
            for compacted in (False, True):
                with self.subTest(field=field, compacted=compacted):
                    case, writer, _ = self.fixture(field, shared=True)
                    request = self.capture(case, writer, 'Committed identity')
                    writer.apply(request)
                    if compacted:
                        entry = writer.retirement_entry(request)
                        repository = StateRepository(case.root / 'canonical' / 'library.json')
                        path = ('settings', 'field_ack')
                        repository.save({'settings': {'field_ack': entry}})
                        verification = repository.verify_selected_values({path: entry})
                        fields.retire_acknowledged_receipt(case.data, entry, repository=repository,
                            verification=verification, acknowledgement_path=path)
                    case.case.mutate("UPDATE djmdContent SET Analysed=17 WHERE ID='1'")
                    before = case.case.state()
                    cold = fields.SourceMetadataFieldStore(writer.authority, case.data)
                    with mock.patch.object(cold, '_apply_rows', side_effect=AssertionError('Replay drift wrote SQL')):
                        with self.assertRaises((RecoveryRequired, WriteProofError)):
                            cold.retry_request(request)
                        with self.assertRaises((RecoveryRequired, WriteProofError)):
                            cold.apply(request)
                    self.assertEqual(case.case.state(), before)

    def test_process_commit_loss_cold_recovery_replay_and_current_ack_retirement(self):
        script = '''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_metadata_field_store as f,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:f.APPLICATION_VERSION
w=f.SourceMetadataFieldStore(f.FieldAuthority(**json.loads(sys.argv[1])),Path(sys.argv[2]))
m._fault=lambda phase:os._exit(73) if phase==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        for field, action in (('album', 'create'), ('genre', 'reuse'), ('label', 'clear')):
            for phase in ('journal-ready', 'before-commit', 'after-commit'):
                with self.subTest(field=field, action=action, phase=phase):
                    case, writer, _ = self.fixture(field, shared=True)
                    value = '' if action == 'clear' else 'Recovery name'
                    if action == 'reuse':
                        self.actor(case, field, name=value)
                    request = self.capture(case, writer, value)
                    before = case.case.state()
                    counter = self.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')['int_1']
                    child = subprocess.run([sys.executable, '-c', script, json.dumps(asdict(writer.authority)),
                        str(case.data), json.dumps(request), phase], capture_output=True, timeout=30)
                    self.assertEqual(child.returncode, 73, child.stderr.decode())
                    cold = fields.SourceMetadataFieldStore(writer.authority, case.data)
                    self.assertEqual(cold.recover(), 'committed' if phase == 'after-commit' else 'rolled-back')
                    if phase != 'after-commit':
                        self.assertEqual(case.case.state(), before)
                    cold.apply(cold.retry_request(request))
                    committed = case.case.state()
                    self.assertEqual(self.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')['int_1'],
                                     counter + (4 if field == 'album' else 2))
                    entry = cold.retirement_entry(request)
                    self.assertEqual(entry['format'], fields.RETIREMENT_FORMAT_V4)
                    repository = StateRepository(case.root / 'canonical' / 'library.json')
                    path = ('settings', 'field_ack')
                    repository.save({'settings': {'field_ack': entry}})
                    stale = repository.verify_selected_values({path: entry})
                    repository.save({'settings': {'field_ack': entry, 'theme_accent': 'blue'}})
                    with self.assertRaises(RecoveryRequired):
                        fields.retire_acknowledged_receipt(case.data, entry, repository=repository,
                            verification=stale, acknowledgement_path=path)
                    current = repository.verify_selected_values({path: entry})
                    fields.retire_acknowledged_receipt(case.data, entry, repository=repository,
                        verification=current, acknowledgement_path=path)
                    receipt = cold.root / 'metadata-receipts' / (request['operation_id'] + '.json')
                    self.assertEqual(json.loads(receipt.read_bytes())['format'], fields.ACK_FORMAT_V4)
                    with mock.patch.object(cold, '_apply_rows', side_effect=AssertionError('Compacted replay wrote SQL')):
                        cold.apply(request)
                    self.assertEqual(case.case.state(), committed)
                    self.assertFalse(cold.journal.exists())


if __name__ == '__main__':
    unittest.main()

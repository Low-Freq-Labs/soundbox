"""Independent measured scalar windows plus explicitly synthetic row guards."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import unittest

from soundbox import rekordbox_hot_cue_profile as hot_cue
from soundbox.rekordbox_write import ConflictError, WriteProofError


class AnalysedHotCueProfile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reference = json.loads((Path(__file__).parent / 'fixtures' /
            'native-hot-cue-auto-load-analysed-688.json').read_bytes())

    def generated_window(self, index=0):
        measured = self.reference['cases'][index]
        # Identity/technical/album cells are synthetic conservative eligibility
        # inputs. They are deliberately absent from the immutable native reference.
        target = dict(ID='1', UUID='00000000-0000-4000-8000-000000000001',
            FolderPath='/synthetic/generated.wav', FileType=11, ServiceID=0,
            ContentLink=14, AlbumID='', OpaqueCell='keep exactly',
            **measured['target_before'])
        counter = dict(registry_id='localUpdateCount', int_1=measured['counter_before'],
                       OpaqueCell='registry unchanged')
        request = dict(operation_id='a' * 32, library_id='123', track_id=target['ID'],
            track_uuid=target['UUID'], path=target['FolderPath'], field='hot_cue_auto_load',
            expected=measured['target_before']['HotCueAutoLoad'],
            value=measured['target_after']['HotCueAutoLoad'],
            timestamp=measured['target_after']['updated_at'])
        return dict(target=target, counter=counter), request

    def test_both_measured_windows_reconstruct_exact_raw_counter_revision_and_clocks(self):
        for index, measured in enumerate(self.reference['cases']):
            snapshot, request = self.generated_window(index)
            before = deepcopy(snapshot)
            changes, after = hot_cue.plan(snapshot, request, profile=hot_cue.PROFILE)
            self.assertEqual(snapshot, before)
            self.assertEqual(len(changes), 2)
            expected = dict(before['target'], **measured['target_after'])
            self.assertEqual(after['target'], expected)
            self.assertEqual(after['counter'], dict(before['counter'], int_1=measured['counter_after']))
            self.assertEqual(after['target']['DeliveryControl'], 'on')
            self.assertEqual({key for key in expected if expected[key] != before['target'][key]},
                             {'HotCueAutoLoad', 'TrackInfoUpdated', 'rb_local_usn', 'updated_at'})

    def test_closed_directed_transition_catalog_and_true_noops(self):
        accepted = {('on', ''), ('', 'ON')}
        for before in ('on', '', 'ON'):
            for after in ('on', '', 'ON'):
                if (before, after) in accepted:
                    hot_cue.validate_transition(before, after)
                else:
                    with self.subTest(before=before, after=after), self.assertRaises(WriteProofError):
                        hot_cue.validate_transition(before, after)
                if before == after:
                    hot_cue.validate_transition(before, after, allow_noop=True)
        for invalid in (None, True, False, 0, 1, 'On', 'Off', 'off', b'on'):
            for before, after in ((invalid, ''), ('on', invalid)):
                with self.subTest(before=before, after=after), self.assertRaises(WriteProofError):
                    hot_cue.validate_transition(before, after, allow_noop=True)

    def test_editor_preserves_exact_unchanged_on_and_uses_uppercase_only_after_off(self):
        for display, before, expected in (('On', 'on', 'on'), ('On', 'ON', 'ON'),
                                         ('On', '', 'ON'), ('Off', 'on', ''), ('Off', '', '')):
            self.assertEqual(hot_cue.encode_switch(display, before), expected)
        for display, before in (('Off', 'ON'), ('on', ''), ('ON', ''), (True, ''), ('On', None)):
            with self.subTest(display=display, before=before), self.assertRaises(WriteProofError):
                hot_cue.encode_switch(display, before)

    def test_eligibility_never_fills_missing_or_wrong_typed_conservative_cells(self):
        snapshot, _request = self.generated_window()
        target = snapshot['target']
        hot_cue.validate_eligibility(target)
        hot_cue.validate_eligibility(dict(target, AlbumID=None))
        for key in ('Analysed', 'FileType', 'ServiceID', 'ContentLink', 'rb_data_status',
                    'rb_local_data_status', 'rb_local_deleted', 'rb_local_synced',
                    'usn', 'AlbumID', 'DeliveryControl', 'HotCueAutoLoad'):
            changed = dict(target)
            changed.pop(key)
            with self.subTest(missing=key), self.assertRaises(WriteProofError):
                hot_cue.validate_eligibility(changed)
        for key, values in {
            'Analysed': (0, '105', True), 'FileType': (1, '11', True),
            'ServiceID': (1, '0', False), 'ContentLink': (0, '14', True),
            'rb_local_synced': (1, '0', False), 'usn': (0, '0'),
            'AlbumID': ('12', 0, False), 'DeliveryControl': ('', 'ON', None),
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(WriteProofError):
                    hot_cue.validate_eligibility(dict(target, **{key: value}))

    def test_identity_counter_revision_and_profile_refuse_without_mutation(self):
        snapshot, request = self.generated_window()
        for key, value in (('ID', '2'), ('UUID', 'other'), ('FolderPath', '/other.wav'),
                           ('HotCueAutoLoad', 'ON')):
            changed = deepcopy(snapshot)
            changed['target'][key] = value
            with self.subTest(key=key), self.assertRaises(ConflictError):
                hot_cue.plan(changed, request, profile=hot_cue.PROFILE)
        for value in (True, '383293', 0, -1, 2**31 - 1):
            changed = deepcopy(snapshot)
            changed['counter']['int_1'] = value
            with self.subTest(counter=value), self.assertRaises(WriteProofError):
                hot_cue.plan(changed, request, profile=hot_cue.PROFILE)
        for value in (None, 4, True, '', '04', '-1', '4.0'):
            changed = deepcopy(snapshot)
            changed['target']['TrackInfoUpdated'] = value
            with self.subTest(revision=value), self.assertRaises(WriteProofError):
                hot_cue.plan(changed, request, profile=hot_cue.PROFILE)
        with self.assertRaises(WriteProofError):
            hot_cue.plan(snapshot, request, profile='local-bare-hot-cue-auto-load-v1')

    def test_leaf_request_rejects_outer_or_unknown_extensions(self):
        _snapshot, request = self.generated_window()
        hot_cue.validate_request(request)
        for extension in ({'profile': hot_cue.PROFILE}, {'format': hot_cue.REQUEST_FORMAT}, {'unknown': 1}):
            with self.subTest(extension=extension), self.assertRaises(WriteProofError):
                hot_cue.validate_request(dict(request, **extension))

    def test_sql_authorizer_denies_publish_cues_insert_delete_and_foreign_database(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.executescript('CREATE TABLE djmdContent(ID TEXT, HotCueAutoLoad TEXT, '
            'TrackInfoUpdated TEXT, rb_local_usn INTEGER, updated_at TEXT, DeliveryControl TEXT);'
            'INSERT INTO djmdContent VALUES("1","on","4",1,"before","on");'
            'CREATE TABLE djmdCue(ID TEXT); INSERT INTO djmdCue VALUES("cue");'
            'CREATE TABLE agentRegistry(registry_id TEXT,int_1 INTEGER);'
            'INSERT INTO agentRegistry VALUES("localUpdateCount",1);'
            'ATTACH DATABASE ":memory:" AS foreign_db;'
            'CREATE TABLE foreign_db.djmdContent(HotCueAutoLoad TEXT);'
            'INSERT INTO foreign_db.djmdContent VALUES("on");')
        conn.set_authorizer(hot_cue._authorizer)
        for sql in ('UPDATE djmdContent SET DeliveryControl=""',
                    'UPDATE djmdCue SET ID="changed"', 'DELETE FROM djmdContent',
                    'INSERT INTO djmdContent(ID) VALUES("2")',
                    'UPDATE foreign_db.djmdContent SET HotCueAutoLoad=""'):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                conn.execute(sql)
        conn.execute('UPDATE djmdContent SET HotCueAutoLoad="",TrackInfoUpdated="5",'
                     'rb_local_usn=3,updated_at="after" WHERE ID="1"')
        self.assertEqual(conn.execute('SELECT DeliveryControl FROM djmdContent').fetchall(), [('on',)])
        self.assertEqual(conn.execute('SELECT * FROM djmdCue').fetchall(), [('cue',)])

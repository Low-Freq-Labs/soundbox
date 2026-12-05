"""Exact modern Artist→Album composition on disposable encrypted sources.

This proves technical composition of existing native laws, not a new native
application reopen campaign or the desktop's separate first-user admission.
"""
from copy import deepcopy
from dataclasses import asdict, replace
import json
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock
from uuid import uuid4

from desktop.metadata_save_controller import confirmed_assertions
from soundbox import metadata_save as saves
from soundbox import native_metadata_plan as historical
from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_ordinary_related as related
from soundbox import rekordbox_ordinary_text as text
from soundbox.rekordbox_write import ConflictError, WriteProofError
from soundbox.state_repository import StateRepository, read_state
from tests import test_ordinary_related_metadata as fixtures

_SAVE_PATH = ('settings', 'chain')


class ModernMetadataChain(unittest.TestCase):
    def fixture(self, artist_action='create', album_action='create', *, album_null=False):
        helper = fixtures.OrdinaryRelatedMetadata()
        self.addCleanup(helper.doCleanups)
        case, album, _reference = helper.fixture('album', shared=True)
        case.case.retirement_case(synced=True, create=artist_action != 'reuse')
        case.case.mutate("UPDATE djmdAlbum SET AlbumArtistID='600',Compilation=1,"
            "ImagePath='retained album artwork',SearchStr='retained album search',"
            "rb_local_synced=1,usn=NULL WHERE ID='600'")
        artist = fields.SourceMetadataFieldStore(replace(album.authority, field='artist',
            profile=text.PROFILE, format=fields.AUTHORITY_FORMAT_V5), case.data)
        values = dict(artist='' if artist_action == 'clear' else
                      '東京 destination' if artist_action == 'reuse' else 'New Artist café 音楽',
                      album='' if album_action == 'clear' else 'New Album café 音楽')
        if album_action == 'reuse':
            helper.actor(case, 'album', name=values['album'])
        if album_null:
            case.case.mutate("UPDATE djmdContent SET AlbumID=NULL WHERE ID='1'")
        target = helper.row(case, 'djmdContent', '1')
        scope = dict(source=str(case.database), kind='rekordbox-db', library_id='123')
        binding = dict(local_id='selected', native_id='1', track_uuid=target['UUID'], path=target['FolderPath'])
        info = {'selected': {**values, 'comments': 'Independent untouched draft'}}
        overlays, tokens = saves.capture_overlays(info, {}, 'selected', ('album', 'artist'))
        # The user's supplied order intentionally opposes the dependency order.
        changes = dict(album=values['album'], artist=values['artist'])
        raw, names = self.readback(helper, case)
        save = saves.build(scope, binding, changes, raw,
            profiles={'artist': text.PROFILE, 'album': related.PROFILE}, overlays=overlays, related_names=names)
        self.assertEqual([row['field'] for row in save['fields']], ['artist', 'album'])
        repository = StateRepository(case.root / 'chain-canonical' / 'library.json')
        repository.save({'settings': {'chain': save, 'track_info': info, 'tokens': tokens}})
        return dict(helper=helper, case=case, artist=artist, album=album, scope=scope,
                    binding=binding, info=info, tokens=tokens, save=save, repository=repository,
                    values=values, album_null=album_null)

    @staticmethod
    def readback(helper, case):
        target = helper.row(case, 'djmdContent', '1')
        result = deepcopy(target)
        names = {}
        for field, table, column in (('artist', 'djmdArtist', 'ArtistID'), ('album', 'djmdAlbum', 'AlbumID')):
            actor = helper.row(case, table, target[column]) if target[column] not in (None, '') else None
            names[field] = actor['Name'] if actor else ''
            if actor:
                result[table + '.UUID'] = actor['UUID']
        return result, names

    def capture(self, context, *, deny_mutations=False):
        save = context['save']
        captured = {}
        mutations = []
        forbidden = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
                     sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_DROP_TABLE,
                     sqlite3.SQLITE_ALTER_TABLE, sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_DROP_INDEX}

        def authorize(action, table, _column, _database, _trigger):
            if action in forbidden:
                mutations.append((action, table))
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        for row in save['fields']:
            if row['noop']:
                continue
            writer = context[row['field']]
            original = writer.lease._connect

            def connection(original=original):
                opened = original()
                opened.set_authorizer(authorize)
                return opened

            options = dict(raw_expected=row['raw_expected'], operation_id=row['operation_id'],
                           assertions=confirmed_assertions(save))
            if row['field'] == 'album':
                options['preceding'] = [captured['artist']]
            if deny_mutations:
                with mock.patch.object(writer.lease, '_connect', side_effect=connection):
                    captured[row['field']] = writer.capture_request('1', context['binding']['track_uuid'],
                        context['binding']['path'], row['field'], row['value'], row['expected'], **options)
            else:
                captured[row['field']] = writer.capture_request('1', context['binding']['track_uuid'],
                    context['binding']['path'], row['field'], row['value'], row['expected'], **options)
        self.assertFalse(mutations)
        ready = saves.freeze_requests(save, captured)
        context['repository'].commit_patch(context['repository'].prepare_patch({_SAVE_PATH: ready}))
        context['save'] = ready
        return captured

    def ack(self, context, written):
        raw, names = self.readback(context['helper'], context['case'])
        save, info, tokens = saves.acknowledge(context['save'], scope=context['scope'],
            binding=context['binding'], observed_raw=raw, written_raw=written,
            related_names=names, info=context['info'], tokens=context['tokens'])
        context['repository'].commit_patch(context['repository'].prepare_patch({_SAVE_PATH: save,
            ('settings', 'track_info'): info, ('settings', 'tokens'): tokens}))
        context.update(save=save, info=info, tokens=tokens)
        return save

    def execute(self, context, requests):
        for expected in ('artist', 'album'):
            row, proof = saves.durable_next_field(context['save'], context['repository'], _SAVE_PATH)
            self.assertEqual(row['field'], expected)
            self.assertTrue(context['repository'].current_verification(proof))
            assertions = confirmed_assertions(context['save'])
            if row['noop']:
                written = self.readback(context['helper'], context['case'])[0]
            else:
                following = [requests['album']] if expected == 'artist' and 'album' in requests else []
                written = context[expected].apply(row['request'], following=following, assertions=assertions)
            self.ack(context, written)
        self.assertIsNone(saves.next_field(context['save']))

    def test_all_modern_artist_and_album_actions_compose_with_shared_synced_bookkeeping(self):
        for artist_action in ('create', 'reuse', 'clear'):
            for album_action in ('create', 'reuse', 'clear'):
                with self.subTest(artist=artist_action, album=album_action):
                    context = self.fixture(artist_action, album_action)
                    helper, case = context['helper'], context['case']
                    before = case.case.state()
                    source = case.database.read_bytes()
                    old_artist = helper.row(case, 'djmdArtist', '600')
                    old_album = helper.row(case, 'djmdAlbum', '600')
                    other = helper.row(case, 'djmdContent', '2')
                    revision = int(helper.row(case, 'djmdContent', '1')['TrackInfoUpdated'] or 0)
                    audio, xml = case.audio.read_bytes(), context['album'].xml.read_bytes()
                    counter = helper.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')['int_1']
                    requests = self.capture(context, deny_mutations=True)
                    self.assertEqual(case.case.state(), before)
                    self.assertEqual(case.database.read_bytes(), source)
                    self.assertEqual(requests['artist']['album_expected'], '600')
                    self.execute(context, requests)
                    raw, names = self.readback(helper, case)
                    self.assertEqual(names, context['values'])
                    self.assertEqual(helper.row(case, 'djmdArtist', '600'), old_artist)
                    after_album = helper.row(case, 'djmdAlbum', '600')
                    self.assertEqual({key: value for key, value in after_album.items()
                                      if key not in ('rb_local_usn', 'updated_at')},
                                     {key: value for key, value in old_album.items()
                                      if key not in ('rb_local_usn', 'updated_at')})
                    self.assertEqual(helper.row(case, 'djmdContent', '2'), other)
                    self.assertEqual(raw['TrackInfoUpdated'], str(revision + 2))
                    expected_increment = (4 if artist_action == 'create' else 3) + (4 if album_action == 'create' else 2)
                    self.assertEqual(helper.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')['int_1'],
                                     counter + expected_increment)
                    allowed = {'djmdContent', 'agentRegistry', 'djmdAlbum'}
                    if artist_action == 'create':
                        allowed.add('djmdArtist')
                    helper.assert_delta(case, before, allowed)
                    self.assertEqual((case.audio.read_bytes(), context['album'].xml.read_bytes()), (audio, xml))
                    self.assertEqual(context['info'], {'selected': {'comments': 'Independent untouched draft'}})

    def test_null_album_create_reuse_and_noop_clear_retain_original_typed_observation(self):
        for artist_action in ('create', 'reuse', 'clear'):
            for album_action in ('create', 'reuse', 'clear'):
                with self.subTest(artist=artist_action, album=album_action):
                    context = self.fixture(artist_action, album_action, album_null=True)
                    helper, case = context['helper'], context['case']
                    original_album = helper.row(case, 'djmdAlbum', '600')
                    before_state = case.case.state()
                    original_target = helper.row(case, 'djmdContent', '1')
                    original_other = helper.row(case, 'djmdContent', '2')
                    counter = helper.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')['int_1']
                    audio, xml = case.audio.read_bytes(), context['album'].xml.read_bytes()
                    before = case.database.read_bytes()
                    requests = self.capture(context, deny_mutations=True)
                    self.assertEqual(case.database.read_bytes(), before)
                    artist_row, album_row = context['save']['fields']
                    self.assertIsNone(artist_row['request']['album_expected'])
                    self.assertIsNone(album_row['raw_expected'])
                    if album_action == 'clear':
                        self.assertTrue(album_row['noop'])
                        self.assertIsNone(album_row['request'])
                        self.assertNotIn('album', requests)
                    else:
                        self.assertEqual(requests['album']['raw_expected'], '')
                    canonical = read_state(context['repository'].path)['settings']['chain']
                    self.assertIsNone(canonical['fields'][1]['raw_expected'])
                    self.execute(context, requests)
                    raw, names = self.readback(helper, case)
                    self.assertEqual(names, context['values'])
                    self.assertEqual(helper.row(case, 'djmdAlbum', '600'), original_album)
                    self.assertIsNone(context['save']['fields'][1]['raw_expected'])
                    self.assertEqual(helper.row(case, 'djmdContent', '2'), original_other)
                    self.assertEqual(raw['TrackInfoUpdated'], str(int(original_target['TrackInfoUpdated'])
                        + (1 if album_action == 'clear' else 2)))
                    increment = (3 if artist_action == 'create' else 2) + (
                        4 if album_action == 'create' else 2 if album_action == 'reuse' else 0)
                    self.assertEqual(helper.row(case, 'agentRegistry', 'localUpdateCount', key='registry_id')['int_1'],
                                     counter + increment)
                    allowed = {'djmdContent', 'agentRegistry'}
                    if artist_action == 'create':
                        allowed.add('djmdArtist')
                    if album_action == 'create':
                        allowed.add('djmdAlbum')
                    helper.assert_delta(case, before_state, allowed)
                    self.assertEqual((case.audio.read_bytes(), context['album'].xml.read_bytes()), (audio, xml))

    def test_foreign_null_to_empty_before_artist_cannot_borrow_causal_normalization(self):
        context = self.fixture(album_null=True)
        requests = self.capture(context)
        context['case'].case.mutate("UPDATE djmdContent SET AlbumID='' WHERE ID='1'")
        before = context['case'].case.state()
        with mock.patch.object(context['artist'], '_apply_rows', side_effect=AssertionError('Foreign drift reached SQL')):
            with self.assertRaises(ConflictError):
                context['artist'].apply(requests['artist'], following=[requests['album']])
        self.assertEqual(context['case'].case.state(), before)
        self.assertFalse(context['artist'].journal.exists())

    def test_reverse_persisted_order_and_historical_mixed_profiles_remain_refused(self):
        context = self.fixture()
        before = context['case'].case.state()
        reversed_save = deepcopy(context['save'])
        reversed_save['fields'].reverse()
        with self.assertRaises(WriteProofError):
            saves.validate(reversed_save)
        overlays, _ = saves.capture_overlays({}, {}, 'selected', ('artist', 'album'))
        raw, names = self.readback(context['helper'], context['case'])
        with self.assertRaises(WriteProofError):
            saves.build(context['scope'], context['binding'], {'artist': 'Changed artist', 'album': 'Changed album'},
                raw, profiles={'artist': historical.UNICODE_PROFILE,
                               'album': fields.profile_for('album')}, overlays=overlays, related_names=names)
        requests = self.capture(context)
        with mock.patch.object(context['album'].lease, '_connect', side_effect=AssertionError('Reverse chain reached SQL')):
            with self.assertRaises(WriteProofError):
                context['album'].apply(requests['album'], following=[requests['artist']])
        self.assertEqual(context['case'].case.state(), before)

    def test_null_album_noop_projects_only_after_exact_ack_and_never_dispatches_a_setter(self):
        context = self.fixture(album_action='clear', album_null=True)
        requests = self.capture(context)
        artist_row, album_row = context['save']['fields']
        self.assertIsNone(saves.assertion_raw(context['save'], album_row))
        written = context['artist'].apply(requests['artist'], assertions=confirmed_assertions(context['save']))
        self.assertEqual(written['AlbumID'], '')
        self.assertIsNone(saves.assertion_raw(context['save'], album_row))
        self.ack(context, written)
        self.assertEqual(context['save']['cursor'], 1)
        self.assertEqual(saves.assertion_raw(context['save'], context['save']['fields'][1]), '')
        forged = deepcopy(context['save'])
        forged['results'][0]['operation_id'] = uuid4().hex
        with self.assertRaises(WriteProofError):
            saves.assertion_raw(forged, forged['fields'][1])
        forged = deepcopy(context['save'])
        forged['results'][0]['raw_value'] = '600'
        with self.assertRaises(WriteProofError):
            saves.assertion_raw(forged, forged['fields'][1])
        before = context['case'].database.read_bytes()
        counter = context['helper'].row(context['case'], 'agentRegistry', 'localUpdateCount', key='registry_id')
        with mock.patch.object(context['album'], 'apply', side_effect=AssertionError('No-op dispatched setter')):
            self.ack(context, self.readback(context['helper'], context['case'])[0])
        self.assertEqual(context['save']['cursor'], 2)
        self.assertEqual(context['case'].database.read_bytes(), before)
        self.assertEqual(context['helper'].row(context['case'], 'agentRegistry', 'localUpdateCount', key='registry_id'), counter)
        self.assertIsNone(read_state(context['repository'].path)['settings']['chain']['fields'][1]['raw_expected'])

    def test_newer_equal_text_token_and_wrong_related_uuid_survive_old_chain_ack(self):
        context = self.fixture()
        requests = self.capture(context)
        written = context['artist'].apply(requests['artist'], following=[requests['album']])
        raw, names = self.readback(context['helper'], context['case'])
        with self.assertRaises(WriteProofError):
            saves.acknowledge(context['save'], scope=context['scope'], binding=context['binding'],
                observed_raw={**raw, 'djmdArtist.UUID': str(uuid4())}, written_raw=written,
                related_names=names, info=context['info'], tokens=context['tokens'])
        newer = uuid4().hex
        context['tokens']['selected']['artist'] = newer
        self.ack(context, written)
        self.assertEqual(context['info']['selected']['artist'], context['values']['artist'])
        self.assertEqual(context['tokens']['selected']['artist'], newer)
        written = context['album'].apply(requests['album'], assertions=confirmed_assertions(context['save']))
        self.ack(context, written)
        self.assertEqual(context['tokens']['selected']['artist'], newer)
        self.assertEqual(context['info']['selected'],
            {'artist': context['values']['artist'], 'comments': 'Independent untouched draft'})

    def test_missing_or_wrong_typed_artist_album_evidence_never_reaches_sql(self):
        context = self.fixture(album_null=True)
        requests = self.capture(context)
        variants = [{key: value for key, value in requests['artist'].items() if key != 'album_expected'},
                    {**requests['artist'], 'album_expected': 0}]
        before = context['case'].case.state()
        with mock.patch.object(context['artist'].lease, '_connect', side_effect=AssertionError('Bad typed evidence reached SQL')):
            for request in variants:
                with self.assertRaises(WriteProofError):
                    context['artist'].apply(request, following=[requests['album']])
        wrong_album = {**requests['album'], 'raw_expected': None}
        with mock.patch.object(context['artist'], '_apply_rows', side_effect=AssertionError('Bad causal raw reached SQL')):
            with self.assertRaises((ConflictError, WriteProofError)):
                context['artist'].apply(requests['artist'], following=[wrong_album])
        self.assertEqual(context['case'].case.state(), before)

    def test_after_artist_commit_loss_cold_recovery_reuses_exact_album_request_and_canonical_cursor(self):
        script = '''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_metadata_field_store as f,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:f.APPLICATION_VERSION
w=f.SourceMetadataFieldStore(f.FieldAuthority(**json.loads(sys.argv[1])),Path(sys.argv[2]))
m._fault=lambda phase:os._exit(73) if phase=='after-commit' else None
w.apply(json.loads(sys.argv[3]),following=json.loads(sys.argv[4]))
'''
        for album_null, album_action in ((False, 'create'), (False, 'reuse'), (False, 'clear'),
                                         (True, 'create'), (True, 'reuse'), (True, 'clear')):
            with self.subTest(album_null=album_null, album=album_action):
                context = self.fixture(album_action=album_action, album_null=album_null)
                requests = self.capture(context)
                frozen_album = deepcopy(context['save']['fields'][1])
                following = [requests['album']] if 'album' in requests else []
                child = subprocess.run([sys.executable, '-c', script,
                    json.dumps(asdict(context['artist'].authority)), str(context['case'].data),
                    json.dumps(requests['artist']), json.dumps(following)], capture_output=True, timeout=30)
                self.assertEqual(child.returncode, 73, child.stderr.decode())
                canonical = read_state(context['repository'].path)['settings']['chain']
                self.assertEqual(canonical['cursor'], 0)
                self.assertEqual(canonical['fields'][1], frozen_album)
                cold = fields.SourceMetadataFieldStore(context['artist'].authority, context['case'].data)
                self.assertEqual(cold.recover(), 'committed')
                with mock.patch.object(cold, '_apply_rows', side_effect=AssertionError('Artist recovery wrote twice')):
                    written = cold.apply(cold.retry_request(requests['artist']))
                self.ack(context, written)
                self.assertEqual(context['save']['fields'][1], frozen_album)
                if 'album' in requests:
                    with mock.patch.object(context['album'], 'capture_request', side_effect=AssertionError('Album recaptured')):
                        written = context['album'].apply(requests['album'], assertions=confirmed_assertions(context['save']))
                else:
                    written = self.readback(context['helper'], context['case'])[0]
                self.ack(context, written)
                self.assertEqual(read_state(context['repository'].path)['settings']['chain']['cursor'], 2)
                self.assertEqual(self.readback(context['helper'], context['case'])[1], context['values'])


if __name__ == '__main__':
    unittest.main()

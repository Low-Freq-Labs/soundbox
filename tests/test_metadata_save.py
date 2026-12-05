"""Complete frozen Save ownership across storage failure, readback and newer drafts."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from soundbox import metadata_fields as fields, metadata_save as saves
from soundbox import native_metadata_plan as text_plan, rekordbox_metadata_store as legacy
from soundbox import rekordbox_hot_cue_profile as analysed
from soundbox.state_repository import StateRepository, StateChangedError, read_state
from soundbox.rekordbox_write import ConflictError, WriteProofError, _connect

SCOPE = dict(source='/generated/master.db', kind='rekordbox-db', library_id='123')
BINDING = dict(local_id='local-song', native_id='1', track_uuid='00000000-0000-4000-8000-000000000001',
               path='/generated/song.wav')
PATH = ('settings', 'test_metadata_saves', 'save')


def native_row(values):
    return dict(ID=BINDING['native_id'], UUID=BINDING['track_uuid'], FolderPath=BINDING['path'], **values)


def profile(name):
    if name in ('title', 'artist'):
        return text_plan.UNICODE_PROFILE
    return {
        'album': fields.ALBUM_FIELD_PROFILE, 'genre': fields.GENRE_FIELD_PROFILE,
        'label': fields.LABEL_FIELD_PROFILE, 'year': fields.YEAR_FIELD_PROFILE,
        'release_date': fields.RELEASE_DATE_FIELD_PROFILE, 'comments': fields.COMMENTS_FIELD_PROFILE,
        'play_count': fields.PLAY_COUNT_FIELD_PROFILE, 'rating': fields.RATING_FIELD_PROFILE,
        'color': fields.COLOR_FIELD_PROFILE, 'hot_cue_auto_load': fields.HOT_CUE_AUTO_LOAD_FIELD_PROFILE,
        'key': fields.KEY_FIELD_PROFILE, 'lyricist': fields.LYRICIST_FIELD_PROFILE,
    }[name]


def build(changes, raw, *, info=None, tokens=None, related_names=None, predecessors=(), catalogs=None):
    info, tokens = info or {}, tokens or {}
    overlays, staged_tokens = saves.capture_overlays(info, tokens, BINDING['local_id'], changes)
    profiles = {field.name: profile(field.name) for field in fields.FIELDS if field.editor in changes}
    save = saves.build(SCOPE, BINDING, changes, raw, profiles=profiles, overlays=overlays,
                       related_names=related_names, predecessors=predecessors,catalogs=catalogs)
    return save, staged_tokens


def requests_for(save):
    result = {}
    for row in save['fields']:
        if row['noop']:
            continue
        if row['field'] in ('title', 'artist'):
            request = legacy.request_for(SCOPE['library_id'], BINDING['native_id'], BINDING['track_uuid'], BINDING['path'],
                row['field'], row['value'], row['expected'], operation_id=row['operation_id'])
        else:
            request = dict(operation_id=row['operation_id'], library_id=SCOPE['library_id'], track_id=BINDING['native_id'],
                track_uuid=BINDING['track_uuid'], path=BINDING['path'], field=row['field'], value=row['value'],
                expected=row['expected'], raw_expected=row['raw_expected'], timestamp='2026-12-02 10:00:00.000 +00:00')
            if row['catalog'] is not None:request['catalog_expected']=deepcopy(row['catalog'])
        result[row['field']] = request
    return result


def freeze(save):
    return saves.freeze_requests(save, requests_for(save))


class CompleteMetadataSave(unittest.TestCase):
    def analysed_observation(self, value):
        return native_row(dict(HotCueAutoLoad=value, Analysed=105, FileType=11,
            ServiceID=0, ContentLink=14, AlbumID='', DeliveryControl='on', usn=None,
            rb_data_status=0, rb_local_data_status=0, rb_local_deleted=0, rb_local_synced=0))

    def analysed_save(self, display, raw='on', *, predecessors=()):
        overlays, _tokens = saves.capture_overlays({}, {}, BINDING['local_id'], ('hotCueAutoLoad',))
        return saves.build(SCOPE, BINDING, {'hotCueAutoLoad': display}, {'HotCueAutoLoad': raw},
            profiles={'hot_cue_auto_load': analysed.PROFILE}, overlays=overlays,
            predecessors=predecessors)

    def analysed_request(self, save):
        row = save['fields'][0]
        return dict(format=analysed.REQUEST_FORMAT, profile=analysed.PROFILE,
            operation_id=row['operation_id'], library_id=SCOPE['library_id'],
            track_id=BINDING['native_id'], track_uuid=BINDING['track_uuid'],
            path=BINDING['path'], field='hot_cue_auto_load', expected=row['expected'],
            raw_expected=row['raw_expected'], value=row['value'],
            timestamp='2026-12-03 01:59:01.369 +00:00')

    def test_analysed_latest_causal_result_encodes_uppercase_and_ack_alone_rebases(self):
        first = self.analysed_save('Off')
        first = saves.freeze_requests(first, {'hot_cue_auto_load': self.analysed_request(first)})
        second = self.analysed_save('On', predecessors=[first])
        row = second['fields'][0]
        self.assertEqual((row['raw_expected'], row['expected'], row['value']), ('on', 'on', 'ON'))
        self.assertEqual(row['predecessor'], dict(save_id=first['id'],
            operation_id=first['fields'][0]['operation_id']))
        saves.validate_fifo([first, second])
        with self.assertRaises(WriteProofError):
            saves.freeze_requests(second, {'hot_cue_auto_load': self.analysed_request(second)})
        repository = self.repository()
        repository.save({'settings': {'test_metadata_saves': {'save': second}}})
        with self.assertRaises(WriteProofError):
            saves.durable_next_field(second, repository, PATH)
        original = deepcopy(second)
        ack, _, _ = saves.acknowledge(first, scope=SCOPE, binding=BINDING,
            observed_raw=self.analysed_observation(''), written_raw=self.analysed_observation(''),
            related_names={}, info={}, tokens={})
        rebased = saves.resolve_predecessor(second, ack)
        self.assertEqual(second, original)
        row = rebased['fields'][0]
        self.assertEqual((row['raw_expected'], row['expected'], row['value']), ('', '', 'ON'))
        self.assertEqual(row['operation_id'], original['fields'][0]['operation_id'])
        self.assertIsNone(row['predecessor'])
        ready = saves.freeze_requests(rebased, {'hot_cue_auto_load': self.analysed_request(rebased)})
        self.assertEqual(saves.next_field(ready)['request']['profile'], analysed.PROFILE)

    def test_analysed_latest_on_refuses_later_off_before_admission(self):
        first = self.analysed_save('Off')
        second = self.analysed_save('On', predecessors=[first])
        with self.assertRaises(WriteProofError):
            self.analysed_save('Off', predecessors=[first, second])
        third = self.analysed_save('On', predecessors=[first, second])
        self.assertEqual(third['fields'][0]['predecessor']['save_id'], second['id'])
        saves.validate_fifo([first, second, third])
        for invalid in ([first, third], [second, first], [first, third, second]):
            with self.assertRaises(WriteProofError):
                saves.validate_fifo(invalid)

    def test_analysed_noop_preserves_raw_and_new_request_cannot_borrow_old_profile(self):
        for raw in ('on', 'ON'):
            save = self.analysed_save('On', raw)
            self.assertTrue(save['fields'][0]['noop'])
            self.assertEqual(save['fields'][0]['value'], raw)
            saves.freeze_requests(save, {})
        save = self.analysed_save('Off')
        request = self.analysed_request(save)
        for changes in ({'profile': fields.HOT_CUE_AUTO_LOAD_FIELD_PROFILE}, {'format': 'v1'},
                        {'raw_expected': 'ON'}, {'value': 'on'}):
            with self.subTest(changes=changes), self.assertRaises(WriteProofError):
                saves.freeze_requests(save, {'hot_cue_auto_load': {**request, **changes}})

    def test_analysed_noop_ack_checks_fresh_full_eligibility_envelope(self):
        save = saves.freeze_requests(self.analysed_save('On'), {})
        observed = self.analysed_observation('on')
        for key, value in (('Analysed', 0), ('ServiceID', 1), ('DeliveryControl', '')):
            changed = dict(observed, **{key: value})
            with self.subTest(key=key), self.assertRaises(WriteProofError):
                saves.acknowledge(save, scope=SCOPE, binding=BINDING,
                    observed_raw=changed, written_raw=changed, related_names={}, info={}, tokens={})

    def repository(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repository = StateRepository(root / 'library.json')
        repository.load()
        return repository

    def test_detached_mixed_values_and_tokens_do_not_publish_or_mutate_their_owners(self):
        info = {'local-song': {'rating': '4', 'comments': 'Independent draft'}}
        before = deepcopy(info)
        save, tokens = build({'title': 'New title', 'rating': '5', 'hotCueAutoLoad': 'Off'},
                            dict(Title='Old title', Rating=0, HotCueAutoLoad='on'), info=info)
        self.assertEqual(info, before)
        self.assertNotIn('title', tokens['local-song'])
        self.assertEqual([row['field'] for row in save['fields']], ['title', 'rating', 'hot_cue_auto_load'])
        self.assertEqual(save['fields'][1]['value'], 5)
        self.assertEqual(save['fields'][2]['value'], '')
        save['scope']['source'] = '/changed/master.db'
        self.assertEqual(SCOPE['source'], '/generated/master.db')

    def test_all_requests_must_be_validated_and_frozen_before_the_first_field_is_dispatchable(self):
        save, _ = build({'title': 'New title', 'rating': '5'}, dict(Title='Old title', Rating=0))
        before = deepcopy(save)
        with self.assertRaises(WriteProofError):
            saves.next_field(save)
        requests = requests_for(save)
        for broken in ({'title': requests['title']}, {**requests, 'rating': {**requests['rating'], 'value': '5'}},
                       {**requests, 'rating': {**requests['rating'], 'raw_expected': None}},
                       {**requests, 'rating': {**requests['rating'], 'track_id': '2'}}):
            with self.assertRaises(WriteProofError):
                saves.freeze_requests(save, broken)
            self.assertEqual(save, before)
        ready = saves.freeze_requests(save, requests)
        self.assertEqual(saves.next_field(ready)['field'], 'title')
        requests['rating']['value'] = 1
        self.assertEqual(ready['fields'][1]['request']['value'], 5)
        with self.assertRaises(WriteProofError):
            saves.freeze_requests(ready, requests_for(ready))

    def test_structurally_interacting_artist_album_changes_refuse_the_whole_save_before_any_requests(self):
        for changes in ({'album':'New album','artist':'New artist'}, {'artist':'New artist','album':'New album'}):
            with self.assertRaisesRegex(WriteProofError, 'transition chain'):
                build(changes, {'ArtistID':'10','AlbumID':''}, related_names={'artist':'Old artist'})
        # An unchanged Artist is a readback-only field and cannot alter Album's
        # eligibility. Its captured overlay may still need verified retirement.
        save, _ = build({'artist':'Old artist','album':'New album'}, {'ArtistID':'10','AlbumID':''},
                        related_names={'artist':'Old artist'})
        self.assertTrue(save['fields'][0]['noop'])
        self.assertFalse(save['fields'][1]['noop'])

    def test_actual_canonical_whole_save_is_required_and_newer_repository_revision_expires_dispatch_proof(self):
        repository = self.repository()
        save, _ = build({'title': 'New title', 'rating': '5'}, dict(Title='Old title', Rating=0))
        ready = freeze(save)
        repository.save({'settings': {'test_metadata_saves': {'save': save}}})
        with self.assertRaises(StateChangedError):
            saves.durable_next_field(ready, repository, PATH)
        patch = repository.prepare_patch({PATH: ready})
        self.assertEqual(read_state(repository.path)['settings']['test_metadata_saves']['save'], save)
        repository.commit_patch(patch)
        row, proof = saves.durable_next_field(ready, repository, PATH)
        self.assertEqual(row['field'], 'title')
        self.assertTrue(repository.current_verification(proof))
        repository.save({'settings': {'test_metadata_saves': {'save': ready}, 'unrelated': 'new preference'}})
        self.assertFalse(repository.current_verification(proof))
        self.assertEqual(read_state(repository.path)['settings']['test_metadata_saves']['save'], ready)

    def test_request_or_record_tampering_cannot_reinterpret_raw_cas_or_skip_the_saved_cursor(self):
        save, _ = build({'rating': '5'}, {'Rating': 0})
        ready = freeze(save)
        for mutate in (lambda s: s['fields'][0].update(raw_expected='0'),
                       lambda s: s['fields'][0].update(expected=1),
                       lambda s: s['fields'][0].update(noop=True),
                       lambda s: s['fields'][0]['request'].update(raw_expected=False),
                       lambda s: s.update(cursor=True), lambda s: s.update(cursor=1),
                       lambda s: s.update(format='old-title-artist')):
            broken = deepcopy(ready)
            mutate(broken)
            with self.assertRaises(WriteProofError):
                saves.validate(broken)
        uncaptured = deepcopy(save)
        uncaptured['cursor'] = 1
        with self.assertRaises(WriteProofError):
            saves.validate(uncaptured)

    def test_source_song_and_exact_typed_readback_are_required_before_ack_or_overlay_retirement(self):
        info = {'local-song': {'rating': '4', 'comments': 'Keep'}}
        save, tokens = build({'rating': '5'}, {'Rating': 0}, info=info)
        ready = freeze(save)
        kwargs = dict(scope=SCOPE, binding=BINDING, observed_raw=native_row({'Rating': 5}), written_raw=native_row({'Rating': 5}),
                      related_names={}, info=info, tokens=tokens)
        for change in (dict(scope={**SCOPE, 'library_id': '456'}), dict(binding={**BINDING, 'native_id': '2'}),
                       dict(binding={**BINDING, 'path': '/replacement/song.wav'}),
                       dict(observed_raw=native_row({'Rating': '5'})), dict(observed_raw=native_row({'Rating': 4})),
                       dict(written_raw=native_row({'Rating': True})), dict(observed_raw=native_row({})),
                       dict(observed_raw={'Rating':5}),
                       dict(observed_raw={**native_row({'Rating':5}), 'ID':'2'}),
                       dict(written_raw={**native_row({'Rating':5}), 'UUID':'00000000-0000-4000-8000-000000000002'}),
                       dict(observed_raw={**native_row({'Rating':5}), 'FolderPath':'/different/song.wav'})):
            with self.assertRaises(WriteProofError):
                saves.acknowledge(ready, **{**kwargs, **change})
            self.assertEqual(ready['cursor'], 0)
            self.assertEqual(info['local-song']['rating'], '4')
        ack, updated, updated_tokens = saves.acknowledge(ready, **kwargs)
        self.assertEqual(ack['cursor'], 1)
        self.assertEqual(updated, {'local-song': {'comments': 'Keep'}})
        self.assertEqual(updated_tokens, {})
        self.assertEqual(info['local-song']['rating'], '4')
        self.assertEqual(ready['cursor'], 0)

    def test_final_ack_checks_completed_raw_name_and_catalog_prefix_against_fresh_readback(self):
        from tests.test_metadata_catalog import key
        catalogs={'key':[key('700','Am'),key('701','Em')]}
        ready=freeze(build({'key':'701','title':'Final title'},{'KeyID':'700','Title':'Old title'},catalogs=catalogs)[0])
        ready,_,_=saves.acknowledge(ready,scope=SCOPE,binding=BINDING,
            observed_raw=native_row({'KeyID':'701','Title':'Old title'}),written_raw=native_row({'KeyID':'701'}),
            observed_catalogs=catalogs,related_names={},info={},tokens={})
        before=deepcopy(ready)
        for raw,facts in (({'KeyID':'700','Title':'Final title'},catalogs),
                          ({'KeyID':'701','Title':'Final title'},{'key':[catalogs['key'][0],key('701','F#m')]})):
            with self.assertRaises(WriteProofError):
                saves.acknowledge(ready,scope=SCOPE,binding=BINDING,observed_raw=native_row(raw),
                    written_raw=native_row(raw),observed_catalogs=facts,related_names={},info={},tokens={})
            self.assertEqual(ready,before)
        done,_,_=saves.acknowledge(ready,scope=SCOPE,binding=BINDING,
            observed_raw=native_row({'KeyID':'701','Title':'Final title'}),written_raw=native_row({'Title':'Final title'}),
            observed_catalogs=catalogs,related_names={},info={},tokens={})
        self.assertEqual(done['cursor'],2)
        # An unchanged Artist still owns its captured name and raw ID while a
        # later field completes; equal IDs alone cannot bless a renamed actor.
        ready=freeze(build({'artist':'Artist','year':'2026'},{'ArtistID':'7','ReleaseYear':0},related_names={'artist':'Artist'})[0])
        ready,_,_=saves.acknowledge(ready,scope=SCOPE,binding=BINDING,
            observed_raw=native_row({'ArtistID':'7','ReleaseYear':0}),written_raw=native_row({'ArtistID':'7'}),
            related_names={'artist':'Artist'},info={},tokens={})
        with self.assertRaises(WriteProofError):
            saves.acknowledge(ready,scope=SCOPE,binding=BINDING,
                observed_raw=native_row({'ArtistID':'7','ReleaseYear':2026}),written_raw=native_row({'ReleaseYear':2026}),
                related_names={'artist':'Changed externally'},info={},tokens={})

    def test_related_ack_requires_the_exact_created_identity_even_when_a_different_row_has_the_same_name(self):
        info = {'local-song': {'album': 'Older album overlay', 'comments': 'Keep'}}
        save, tokens = build({'album': 'New album'}, {'AlbumID': ''}, info=info)
        row = save['fields'][0]
        request = dict(operation_id=row['operation_id'], library_id='123', track_id='1',
            track_uuid=BINDING['track_uuid'], path=BINDING['path'], field='album', expected='', raw_expected='',
            value='New album', timestamp='2026-12-02 10:00:00.002 +00:00',
            album_seed=dict(ID='600', UUID='00000000-0000-4000-8000-000000000600',
                            created_at='2026-12-02 10:00:00.000 +00:00', updated_at='2026-12-02 10:00:00.001 +00:00'),
            album_pins={'600': '00000000-0000-4000-8000-000000000600'})
        ready = saves.freeze_requests(save, {'album': request})
        for raw, names in (({'AlbumID': '601'}, {'album': 'New album'}),
                           ({'AlbumID': '600'}, {'album': 'Different album'}),
                           ({'AlbumID': '600','djmdAlbum.UUID':'00000000-0000-4000-8000-000000000601'}, {'album':'New album'})):
            with self.assertRaises(WriteProofError):
                saves.acknowledge(ready, scope=SCOPE, binding=BINDING, observed_raw=native_row(raw), written_raw=native_row(raw),
                                  related_names=names, info=info, tokens=tokens)
        ack, updated, _ = saves.acknowledge(ready, scope=SCOPE, binding=BINDING,
            observed_raw=native_row({'AlbumID': '600','djmdAlbum.UUID':request['album_seed']['UUID']}), written_raw=native_row({'AlbumID': '600'}), related_names={'album': 'New album'},
            info=info, tokens=tokens)
        self.assertEqual(ack['results'], [{'operation_id': row['operation_id'], 'raw_value': '600'}])
        self.assertEqual(updated, {'local-song': {'comments': 'Keep'}})
        altered = deepcopy(ack)
        altered['results'][0]['raw_value'] = '601'
        with self.assertRaises(WriteProofError):
            saves.validate(altered)

    def test_newer_equal_text_gesture_and_unrelated_drafts_survive_older_native_ack(self):
        info = {'local-song': {'rating': '4', 'comments': 'Unrelated draft'}, 'other': {'rating': '2'}}
        save, tokens = build({'rating': '5'}, {'Rating': 0}, info=info)
        ready = freeze(save)
        newer = deepcopy(tokens)
        newer['local-song']['rating'] = 'f' * 32
        for current_info, current_tokens in ((info, newer),
                                            ({**info, 'local-song': {'rating': '3', 'comments': 'New comment'}}, tokens)):
            ack, updated, updated_tokens = saves.acknowledge(ready, scope=SCOPE, binding=BINDING,
                observed_raw=native_row({'Rating': 5}), written_raw=native_row({'Rating': 5}), related_names={}, info=current_info, tokens=current_tokens)
            self.assertEqual(ack['cursor'], 1)
            self.assertIs(updated, current_info)
            self.assertIs(updated_tokens, current_tokens)

    def test_failed_ack_storage_leaves_durable_requests_cursor_overlay_and_tokens_for_restart(self):
        repository = self.repository()
        info = {'local-song': {'rating': '4', 'comments': 'Keep'}}
        save, tokens = build({'rating': '5'}, {'Rating': 0}, info=info)
        ready = freeze(save)
        repository.save({'settings': {'test_metadata_saves': {'save': ready}, 'track_info': info, 'tokens': tokens}})
        ack, updated, updated_tokens = saves.acknowledge(ready, scope=SCOPE, binding=BINDING,
            observed_raw=native_row({'Rating': 5}), written_raw=native_row({'Rating': 5}), related_names={}, info=info, tokens=tokens)
        patch = repository.prepare_patch({PATH: ack, ('settings', 'track_info'): updated, ('settings', 'tokens'): updated_tokens})
        with mock.patch.object(repository.area, 'publish', side_effect=OSError('generated storage refusal')):
            with self.assertRaises(OSError):
                repository.commit_patch(patch)
        restarted = StateRepository(repository.path).load()['settings']
        self.assertEqual(restarted['test_metadata_saves']['save'], ready)
        self.assertEqual(restarted['track_info'], info)
        self.assertEqual(restarted['tokens'], tokens)
        # Retry the exact native result once storage works; no recapture needed.
        repository.commit_patch(repository.prepare_patch({PATH: ack, ('settings', 'track_info'): updated,
                                                         ('settings', 'tokens'): updated_tokens}))
        current = read_state(repository.path)['settings']
        self.assertEqual(current['test_metadata_saves']['save']['cursor'], 1)
        self.assertEqual(current['track_info'], {'local-song': {'comments': 'Keep'}})

    def test_same_value_noop_needs_fresh_readback_and_exact_overlay_ownership_without_native_request(self):
        info = {'local-song': {'hotCueAutoLoad': 'Off'}}
        save, tokens = build({'hotCueAutoLoad': 'Off'}, {'HotCueAutoLoad': ''}, info=info)
        self.assertTrue(saves.next_field(save)['noop'])
        self.assertIsNone(save['fields'][0]['request'])
        ack, updated, _ = saves.acknowledge(save, scope=SCOPE, binding=BINDING,
            observed_raw=native_row({'HotCueAutoLoad': ''}), written_raw=native_row({'HotCueAutoLoad': ''}), related_names={}, info=info, tokens=tokens)
        self.assertEqual(ack['cursor'], 1)
        self.assertEqual(updated, {})
        with self.assertRaises(WriteProofError):
            saves.acknowledge(save, scope=SCOPE, binding=BINDING, observed_raw=native_row({'HotCueAutoLoad': None}),
                written_raw=native_row({'HotCueAutoLoad': ''}), related_names={}, info=info, tokens=tokens)

    def test_newer_same_field_save_rebases_only_from_its_exact_older_ack_and_keeps_newer_intent_ownership(self):
        first, _ = build({'rating':'5'}, {'Rating':0})
        first = freeze(first)
        second, _ = build({'rating':'3'}, {'Rating':0}, predecessors=[first])
        original = deepcopy(second)
        saves.validate_fifo([first, second])
        with self.assertRaises(WriteProofError):
            saves.next_field(second)
        with self.assertRaises(WriteProofError):
            saves.freeze_requests(second, requests_for(second))
        ack, _, _ = saves.acknowledge(first, scope=SCOPE, binding=BINDING, observed_raw=native_row({'Rating':5}),
            written_raw=native_row({'Rating':5}), related_names={}, info={}, tokens={})
        rebased = saves.resolve_predecessor(second, ack)
        self.assertEqual(second, original)
        row, prior = rebased['fields'][0], original['fields'][0]
        self.assertEqual((row['expected'], row['raw_expected'], row['value']), (5,5,3))
        self.assertIsNone(row['predecessor'])
        self.assertEqual((row['operation_id'],row['overlay']), (prior['operation_id'],prior['overlay']))
        saves.validate_fifo([ack,rebased])
        self.assertEqual(saves.next_field(freeze(rebased))['value'],3)
        foreign = deepcopy(ack);foreign['scope']['library_id']='456'
        with self.assertRaises(WriteProofError):
            saves.resolve_predecessor(second,foreign)

    def test_latest_pending_field_operation_owns_the_chain_and_unknown_or_reordered_predecessors_refuse(self):
        first, _ = build({'rating':'5'}, {'Rating':0})
        second, _ = build({'rating':'3'}, {'Rating':0}, predecessors=[first])
        third, _ = build({'rating':'2'}, {'Rating':0}, predecessors=[first,second])
        self.assertEqual(third['fields'][0]['predecessor']['save_id'],second['id'])
        saves.validate_fifo([first,second,third])
        for pending in ([second,first,third], [first,third], [first,first], [first,second,{**third,'id':second['id']}]):
            with self.assertRaises(WriteProofError):
                saves.validate_fifo(pending)
        unbound = deepcopy(second);unbound['fields'][0]['predecessor']=None
        with self.assertRaises(WriteProofError):
            saves.validate_fifo([first,unbound])

    def test_a_later_rating_noop_becomes_a_real_request_after_its_own_queued_predecessor(self):
        first, _ = build({'rating':'5'}, {'Rating':3})
        first = freeze(first)
        second, _ = build({'rating':'3'}, {'Rating':3}, predecessors=[first])
        self.assertTrue(second['fields'][0]['noop'])
        ack, _, _ = saves.acknowledge(first, scope=SCOPE, binding=BINDING, observed_raw=native_row({'Rating':5}),
            written_raw=native_row({'Rating':5}), related_names={}, info={}, tokens={})
        rebased = saves.resolve_predecessor(second,ack)
        self.assertFalse(rebased['fields'][0]['noop'])
        ready = freeze(rebased)
        row = saves.next_field(ready)
        self.assertEqual((row['request']['expected'], row['request']['raw_expected'],row['request']['value']),(5,5,3))

    def test_unmeasured_switch_on_refuses_before_admission_including_initial_noop_after_queued_off(self):
        with self.assertRaises(WriteProofError):build({'hotCueAutoLoad':'On'}, {'HotCueAutoLoad':''})
        first, _ = build({'hotCueAutoLoad':'Off'}, {'HotCueAutoLoad':'on'})
        held=deepcopy(first)
        with self.assertRaises(WriteProofError):
            build({'rating':'5','hotCueAutoLoad':'On'}, {'Rating':0,'HotCueAutoLoad':'on'}, predecessors=[first])
        self.assertEqual(first,held)
        noop,_=build({'hotCueAutoLoad':'On'}, {'HotCueAutoLoad':'on'})
        self.assertTrue(noop['fields'][0]['noop'])
        forged=deepcopy(noop)
        forged['fields'][0]['predecessor']=dict(save_id=first['id'],operation_id=first['fields'][0]['operation_id'])
        with self.assertRaises(WriteProofError):saves.validate_fifo([first,forged])

    def test_key_selection_binds_display_catalog_from_admission_through_capture_and_fresh_readback(self):
        from tests.test_metadata_catalog import key
        catalogs={'key':[key('700','Am'),key('701','Em')]}
        save, tokens=build({'key':'701'},{'KeyID':'700'},catalogs=catalogs)
        ready=freeze(save)
        altered=deepcopy(requests_for(save));altered['key']['catalog_expected'][1]['ScaleName']='Am'
        with self.assertRaises(WriteProofError):saves.freeze_requests(save,altered)
        kwargs=dict(scope=SCOPE,binding=BINDING,observed_raw=native_row({'KeyID':'701'}),
                    written_raw=native_row({'KeyID':'701'}),related_names={},info={},tokens=tokens)
        with self.assertRaises(WriteProofError):saves.acknowledge(ready,**kwargs)
        changed=deepcopy(catalogs);changed['key'][1]['ScaleName']='Am'
        with self.assertRaises(WriteProofError):saves.acknowledge(ready,observed_catalogs=changed,**kwargs)
        ack,_,_=saves.acknowledge(ready,observed_catalogs=catalogs,**kwargs)
        self.assertEqual(ack['results'][0]['raw_value'],'701')

    def test_key_successor_merges_only_exact_known_catalog_rows_from_its_own_predecessor_result(self):
        from tests.test_metadata_catalog import key
        catalogs={'key':[key('700','Am'),key('701','Em'),key('702','Bm')]}
        first,_=build({'key':'701'},{'KeyID':'700'},catalogs=catalogs)
        first=freeze(first)
        second,_=build({'key':'702'},{'KeyID':'700'},catalogs=catalogs,predecessors=[first])
        self.assertEqual([r['ID'] for r in second['fields'][0]['catalog']],['700','702'])
        ack,_,_=saves.acknowledge(first,scope=SCOPE,binding=BINDING,observed_raw=native_row({'KeyID':'701'}),
            written_raw=native_row({'KeyID':'701'}),observed_catalogs=catalogs,related_names={},info={},tokens={})
        rebased=saves.resolve_predecessor(second,ack)
        self.assertEqual([r['ID'] for r in rebased['fields'][0]['catalog']],['701','702'])
        self.assertEqual(freeze(rebased)['fields'][0]['request']['catalog_expected'],rebased['fields'][0]['catalog'])


class GeneratedMixedSave(unittest.TestCase):
    def setUp(self):
        from tests import test_rekordbox_metadata_store as fixture
        from soundbox import rekordbox_cue_store as cues, rekordbox_metadata_field_store as native
        self.native = native
        self.case = fixture.NativeMetadataStore()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.enterContext(mock.patch.object(cues, '_installed_version', return_value=native.APPLICATION_VERSION))
        self.case.mutate("UPDATE djmdContent SET Analysed=0,TrackInfoUpdated='1',ReleaseYear=0,Rating=0,HotCueAutoLoad='on' WHERE ID='1'")
        self.scope = {**SCOPE, 'source': str(self.case.database)}
        self.binding = {**BINDING, 'path': '/synthetic/song.wav'}
        self.writers = {name: native.SourceMetadataFieldStore(native.FieldAuthority(str(self.case.database), '123',
            self.case.schema, name, profile(name), True), self.case.root / 'data') for name in ('year', 'rating', 'hot_cue_auto_load')}
        self.info = {'local-song': {'year': 'Old draft', 'comments': 'Independent comment'}}
        overlays, self.tokens = saves.capture_overlays(self.info, {}, 'local-song', ('year', 'rating', 'hotCueAutoLoad'))
        self.save = saves.build(self.scope, self.binding, {'year': '2026', 'rating': '5', 'hotCueAutoLoad': 'Off'},
            self.raw(), profiles={name: profile(name) for name in self.writers}, overlays=overlays)
        self.repository = StateRepository(self.case.root / 'canonical/library.json')
        self.repository.load()
        self.repository.save({'settings': {'test_metadata_saves': {'save': self.save}, 'track_info': self.info, 'tokens': self.tokens}})

    def raw(self):
        conn = _connect(self.case.database, readonly=True)
        try:
            names = [row[1] for row in conn.execute('PRAGMA table_info(djmdContent)')]
            return dict(zip(names, conn.execute("SELECT * FROM djmdContent WHERE ID='1'").fetchone(), strict=True))
        finally:
            conn.close()

    def capture(self, row):
        return self.writers[row['field']].capture_request(self.binding['native_id'], self.binding['track_uuid'],
            self.binding['path'], row['field'], row['value'], row['expected'], raw_expected=row['raw_expected'],
            operation_id=row['operation_id'])

    def test_every_native_capture_precedes_first_apply_and_each_verified_ack_persists_exact_cursor_and_drafts(self):
        before = self.case.state()
        requests = {row['field']: self.capture(row) for row in self.save['fields']}
        self.assertEqual(self.case.state(), before)
        ready = saves.freeze_requests(self.save, requests)
        with self.assertRaises(StateChangedError):
            saves.durable_next_field(ready, self.repository, PATH)
        self.repository.commit_patch(self.repository.prepare_patch({PATH: ready}))
        info, tokens = self.info, self.tokens
        for name in ('year', 'rating', 'hot_cue_auto_load'):
            row, proof = saves.durable_next_field(ready, self.repository, PATH)
            self.assertEqual(row['field'], name)
            self.assertTrue(self.repository.current_verification(proof))
            written = self.writers[name].apply(row['request'])
            ack, info, tokens = saves.acknowledge(ready, scope=self.scope, binding=self.binding,
                observed_raw=self.raw(), written_raw=written, related_names={}, info=info, tokens=tokens)
            self.repository.commit_patch(self.repository.prepare_patch({PATH: ack, ('settings', 'track_info'): info,
                                                                       ('settings', 'tokens'): tokens}))
            ready = ack
        self.assertIsNone(saves.next_field(ready))
        self.assertEqual(self.raw()['ReleaseYear'], 2026)
        self.assertEqual(self.raw()['Rating'], 5)
        self.assertEqual(self.raw()['HotCueAutoLoad'], '')
        self.assertEqual(info, {'local-song': {'comments': 'Independent comment'}})
        self.assertEqual(read_state(self.repository.path)['settings']['test_metadata_saves']['save']['cursor'], 3)
        self.assertEqual(self.case.mutate("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"), [(46,)])
        self.assertEqual(self.case.writer.xml.read_bytes(), b'<opaque native="preserve"/>')

    def test_stale_last_capture_never_admits_a_partial_mixed_save_or_changes_any_native_field(self):
        self.case.mutate("UPDATE djmdContent SET HotCueAutoLoad='' WHERE ID='1'")
        before = self.case.state()
        requests = {row['field']: self.capture(row) for row in self.save['fields'][:2]}
        with self.assertRaises(ConflictError):
            self.capture(self.save['fields'][2])
        with self.assertRaises(WriteProofError):
            saves.freeze_requests(self.save, requests)
        with self.assertRaises(WriteProofError):
            saves.durable_next_field(self.save, self.repository, PATH)
        self.assertEqual(self.case.state(), before)
        self.assertEqual(read_state(self.repository.path)['settings']['test_metadata_saves']['save'], self.save)

    def test_restart_replays_written_but_unacknowledged_head_without_a_second_native_counter_step(self):
        ready = saves.freeze_requests(self.save, {row['field']: self.capture(row) for row in self.save['fields']})
        self.repository.commit_patch(self.repository.prepare_patch({PATH: ready}))
        head, _ = saves.durable_next_field(ready, self.repository, PATH)
        written = self.writers['year'].apply(head['request'])
        committed = self.case.state()
        # Crash boundary: source committed, canonical cursor still zero.
        restarted_repository = StateRepository(self.repository.path)
        loaded = restarted_repository.load()['settings']['test_metadata_saves']['save']
        row, _ = saves.durable_next_field(loaded, restarted_repository, PATH)
        writer = self.native.SourceMetadataFieldStore(self.writers['year'].authority, self.case.root / 'data')
        self.assertEqual(writer.apply(row['request']), written)
        self.assertEqual(self.case.state(), committed)
        ack, info, tokens = saves.acknowledge(loaded, scope=self.scope, binding=self.binding, observed_raw=self.raw(),
            written_raw=written, related_names={}, info=self.info, tokens=self.tokens)
        restarted_repository.commit_patch(restarted_repository.prepare_patch({PATH: ack, ('settings', 'track_info'): info,
                                                                             ('settings', 'tokens'): tokens}))
        self.assertEqual(saves.durable_next_field(ack, restarted_repository, PATH)[0]['field'], 'rating')

    def test_successor_raw_rebase_and_older_ack_commit_together_across_storage_failure_and_restart(self):
        ready = saves.freeze_requests(self.save, {row['field']: self.capture(row) for row in self.save['fields']})
        latest_tokens = deepcopy(self.tokens)
        latest_tokens['local-song']['year'] = 'f' * 32
        overlays, latest_tokens = saves.capture_overlays(self.info, latest_tokens, 'local-song', ('year',))
        successor = saves.build(self.scope, self.binding, {'year':'2027'}, self.raw(),
            profiles={'year':profile('year')}, overlays=overlays, predecessors=[ready])
        successor_path = ('settings','test_metadata_saves','successor')
        self.repository.commit_patch(self.repository.prepare_patch({PATH:ready, successor_path:successor,
                                                                   ('settings','tokens'):latest_tokens}))
        row, _ = saves.durable_next_field(ready,self.repository,PATH)
        written = self.writers['year'].apply(row['request'])
        ack, info, tokens = saves.acknowledge(ready,scope=self.scope,binding=self.binding,
            observed_raw=self.raw(),written_raw=written,related_names={},info=self.info,tokens=latest_tokens)
        rebased = saves.resolve_predecessor(successor,ack)
        self.assertEqual(info,self.info)  # The newer equal-text draft token survives.
        patch = self.repository.prepare_patch({PATH:ack,successor_path:rebased,
            ('settings','track_info'):info,('settings','tokens'):tokens})
        with mock.patch.object(self.repository.area,'publish',side_effect=OSError('generated paired ACK refusal')):
            with self.assertRaises(OSError):self.repository.commit_patch(patch)
        repository = StateRepository(self.repository.path)
        loaded = repository.load()['settings']
        self.assertEqual(loaded['test_metadata_saves']['save'],ready)
        self.assertEqual(loaded['test_metadata_saves']['successor'],successor)
        before = self.case.state()
        self.assertEqual(self.writers['year'].apply(row['request']),written)
        self.assertEqual(self.case.state(),before)
        repository.commit_patch(repository.prepare_patch({PATH:ack,successor_path:rebased,
            ('settings','track_info'):info,('settings','tokens'):tokens}))
        ready, successor = ack, rebased
        saves.validate_fifo([ready,successor])
        while ready['cursor'] < len(ready['fields']):
            row, _ = saves.durable_next_field(ready,repository,PATH)
            written = self.writers[row['field']].apply(row['request'])
            ready, info, tokens = saves.acknowledge(ready,scope=self.scope,binding=self.binding,
                observed_raw=self.raw(),written_raw=written,related_names={},info=info,tokens=tokens)
            repository.commit_patch(repository.prepare_patch({PATH:ready,('settings','track_info'):info,
                                                               ('settings','tokens'):tokens}))
        successor = saves.freeze_requests(successor,{row['field']:self.capture(row) for row in successor['fields']})
        repository.commit_patch(repository.prepare_patch({successor_path:successor}))
        row, _ = saves.durable_next_field(successor,repository,successor_path)
        self.assertEqual((row['raw_expected'],row['expected'],row['value']),(2026,2026,2027))
        written = self.writers['year'].apply(row['request'])
        successor, info, tokens = saves.acknowledge(successor,scope=self.scope,binding=self.binding,
            observed_raw=self.raw(),written_raw=written,related_names={},info=info,tokens=tokens)
        repository.commit_patch(repository.prepare_patch({successor_path:successor,('settings','track_info'):info,
                                                           ('settings','tokens'):tokens}))
        self.assertEqual(self.raw()['ReleaseYear'],2027)
        self.assertEqual(info,{'local-song':{'comments':'Independent comment'}})
        self.assertEqual(self.case.mutate("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"),[(48,)])


if __name__ == '__main__':
    unittest.main()

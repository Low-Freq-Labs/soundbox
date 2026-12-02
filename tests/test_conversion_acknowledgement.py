"""Copy-on-write acknowledgement preserves current drafts and rollback owners."""
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import unittest

from soundbox import analysis,analysis_jobs,media_conversion_jobs as media,prep_edits,shared_imports,alias_intents,metadata_provenance,source_truth
from soundbox import wave_conversion as wave
from soundbox.library import Library,Track
from soundbox.native_identity import Binding


def fixture(path='/synthetic/song.wav'):
    epoch=[1,2,100,3,4]
    record=dict(engine=analysis.ENGINE,path=path,epoch=epoch,size=100,sha256='a'*64,
                duration=8,bpm=120,key='8A',first_cue=None,beats=[[1,0,120],[2,500,120]])
    record['grid_draft']=dict(origin='manual',base_sha256='a'*64,revision=2,bpm=120,beats=[[1,5,120],[2,505,120]])
    intent=dict(version=1,id='00000000-0000-4000-8000-000000000001',track_id='song',
        source='/synthetic/master.db',library_id='123',path=path,sha256='a'*64,epoch=epoch,
        duration=8,native_ready=False,grid=record['beats'],cues=[],operations=[],prepared=None,error='')
    intent=prep_edits.operation(intent,'cue','add',page='hot',slot=0,position=100)
    unknown={'large':[list(range(30)) for _ in range(100)]}
    settings=dict(analysis_results={analysis.result_key(path):record,'unrelated':deepcopy(record)},
                  pending_prep_edits=[intent],future=unknown,alias=unknown)
    imported={'song':dict(path=path,size=100,file_bookmark='old',audio_sha256='a'*64), 'unrelated':{'keep':['unchanged']}}
    job=dict(id='00000000-0000-4000-8000-000000000002',source='/synthetic/master.db',
             library_id='123',path=path,ids=['song'],native=[],error='')
    receipt=dict(format=wave.FORMAT,operation_id=job['id'],track_id='song',path=path,
                 before_sha256='a'*64,after_sha256='b'*64,before_epoch=epoch,epoch=[1,2,120,5,6],
                 size=120,stage='/synthetic/.soundbox-wave-fixture',frames=352800,sample_rate=44100,
                 channels=2,peak=1,gain=1,gain_db=0,max_error=0,clipped_samples=0)
    return settings,imported,job,receipt


class ConversionAcknowledgement(unittest.TestCase):
    def check_owners(self,settings,imported,updated,records):
        self.assertIsNot(updated,settings);self.assertIsNot(records,imported)
        self.assertIs(updated['future'],settings['future'])
        self.assertIs(updated['alias'],settings['future'])
        self.assertIs(updated['analysis_results']['unrelated'],settings['analysis_results']['unrelated'])
        self.assertIs(records['unrelated'],imported['unrelated'])
        self.assertIsNot(records['song'],imported['song'])
        self.assertIsNot(updated['pending_prep_edits'][0],settings['pending_prep_edits'][0])

    def test_wave_replay_keeps_current_edits_inputs_and_unrelated_owners(self):
        settings,imported,job,receipt=fixture();before=deepcopy((settings,imported))
        updated,records=wave.acknowledge(settings,imported,[receipt,receipt])
        self.assertEqual((settings,imported),before);self.check_owners(settings,imported,updated,records)
        self.assertEqual(len(updated[wave.KEY]),1)
        result=updated['analysis_results'][analysis.result_key(job['path'])]
        self.assertEqual(result['grid_draft']['beats'],settings['analysis_results'][analysis.result_key(job['path'])]['grid_draft']['beats'])
        self.assertEqual(result['grid_draft']['base_sha256'],'b'*64)
        self.assertEqual(updated['pending_prep_edits'][0]['sha256'],'b'*64)
        self.assertEqual(records['song']['audio_sha256'],'b'*64)
        self.assertEqual(wave.acknowledge(updated,records,[receipt]),(updated,records))

    def test_wave_later_invalid_receipt_leaves_every_input_unchanged(self):
        settings,imported,_job,receipt=fixture();before=deepcopy((settings,imported))
        with self.assertRaises(ValueError):wave.acknowledge(settings,imported,[receipt,{**receipt,'after_sha256':'bad'}])
        self.assertEqual((settings,imported),before)

    def test_media_relocation_rebinds_only_exact_tracks_and_preserves_pending_order(self):
        settings,imported,job,receipt=fixture();path=job['path'];target='/synthetic/song-converted.wav'
        track=Track('song','Song','',Path(path).as_uri(),imported=True)
        other=Track('other','Other','','file:///synthetic/other.wav',imported=True)
        lib=Library({'song':track,'other':other},[],job['source'],source_library_id=job['library_id'])
        settings[analysis_jobs.KEY]=analysis_jobs.admit([],lib,[other,track],{})
        settings[shared_imports.KEY]=shared_imports.admit([],lib,[other,track],dict(kind='collection'),{})
        old_detection=settings[analysis_jobs.KEY][0];old_import=settings[shared_imports.KEY][0]
        receipt.update(target=target,original='/recovery/original.wav',facts=dict(duration=8,sample_rate=44100))
        before=deepcopy((settings,imported))
        updated,records=media.acknowledge(settings,imported,job,receipt)
        self.assertEqual((settings,imported),before);self.check_owners(settings,imported,updated,records)
        self.assertIs(updated[analysis_jobs.KEY][0],old_detection)
        self.assertEqual(updated[analysis_jobs.KEY][1]['path'],target)
        self.assertIsNot(updated[shared_imports.KEY][0],old_import)
        self.assertEqual([t['path'] for t in updated[shared_imports.KEY][0]['tracks']],[str(other.path),target])
        self.assertEqual(updated['pending_prep_edits'][0]['path'],target)
        self.assertNotIn('file_bookmark',records['song'])
        self.assertEqual(records['song']['audio_sha256'],'b'*64)
        self.assertNotIn(analysis.result_key(path),updated['analysis_results'])
        self.assertIn(analysis.result_key(target),updated['analysis_results'])

    def test_registered_relocation_persists_logical_binding_for_fresh_native_readback(self):
        settings,imported,job,receipt=fixture('/synthetic/song.flac');target='/synthetic/song.wav'
        uid='00000000-0000-4000-8000-000000000042'
        binding=Binding('song',job['source'],job['library_id'],'42',uid,job['path'])
        settings[shared_imports.BINDINGS]=[asdict(binding)]
        job['native']=[dict(id='42',uuid=uid)]
        receipt.update(target=target,native=job['native'],original='/recovery/original.wav',
                       facts=dict(duration=8,sample_rate=44100))
        before=deepcopy((settings,imported))
        updated,records=media.acknowledge(settings,imported,job,receipt)
        saved=json.loads(json.dumps(updated))
        native=Track('42','Song','',Path(target).as_uri(),source_uuid=uid,source_native_path=target)
        fresh=Library({'42':native},[],job['source'],source_kind='rekordbox-db',source_library_id=job['library_id'])
        projected=shared_imports.project(fresh,saved[shared_imports.BINDINGS],unavailable={})
        self.assertIn('song',projected.tracks_by_id)
        self.assertEqual(projected.source_binding_issues,{})
        self.assertEqual(str(projected.tracks_by_id['song'].path),records['song']['path'])
        self.assertEqual(saved[shared_imports.BINDINGS],[{**asdict(binding),'canonical':target}])
        self.assertEqual((settings,imported),before)

    def registered_relocation(self):
        settings,imported,job,receipt=fixture('/synthetic/song.flac')
        uid='00000000-0000-4000-8000-000000000042'
        settings[shared_imports.BINDINGS]=[asdict(Binding('song',job['source'],job['library_id'],'42',uid,job['path']))]
        job['native']=[dict(id='42',uuid=uid)]
        receipt.update(target='/synthetic/song.wav',native=deepcopy(job['native']),
                       original='/recovery/original.flac',facts=dict(duration=8,sample_rate=44100))
        return settings,imported,job,receipt

    def metadata_relocation(self,*,registered=False):
        settings,imported,job,receipt=self.registered_relocation() if registered else fixture('/synthetic/song.flac')
        receipt.update(target='/synthetic/song.wav',original='/recovery/original.flac',
                       facts=dict(duration=8,sample_rate=44100))
        native_id,uuid=('42',job['native'][0]['uuid']) if registered else ('song','')
        scope=dict(source=job['source'],kind='rekordbox-db',library_id=job['library_id'])
        origin=dict(scope=scope,local_id='song',native_id=native_id,uuid=uuid,path=job['path'],
                    automatic='Original artist',native_artist='Own artist',automatic_title='Original title',
                    native_title='Own title',title_shield='Own title')
        origin=metadata_provenance.seed(origin,title='Original title',artist='Original artist',display_artist='Own artist')
        origin=metadata_provenance.edit(origin,('title','artist'))
        intent=dict(id='0123456789abcdef0123456789abcdef',source=job['source'],library_id=job['library_id'],
            local_id='song',native_id=native_id if registered else '',track_uuid=uuid,path=job['path'],
            field='title',value='Newest deliberate title',request=None,retry=True,error='Preserve this failure',
            curation=metadata_provenance.snapshot(origin,'title',{'song':'Newest deliberate title'}))
        settings['pending_metadata_edits']=[intent]
        settings[alias_intents.ORIGINS]={alias_intents.key(scope,origin):origin}
        if registered:
            settings[source_truth.CURATION]=dict(format=source_truth._FORMAT,active=dict(scope=scope,
                pins={'song':dict(native_id=native_id,uuid=uuid,path=job['path'])},unbound=[],
                playlist_pins={},unbound_playlists=[]),partitions={})
        return settings,imported,job,receipt

    def test_conversion_keeps_uncaptured_metadata_and_undo_origin_bound_to_the_new_path(self):
        for registered in (False,True):
            with self.subTest(registered=registered):
                settings,imported,job,receipt=self.metadata_relocation(registered=registered)
                before=deepcopy((settings,imported));intent=settings['pending_metadata_edits'][0]
                prior=next(iter(settings[alias_intents.ORIGINS].values()))
                updated,records=media.acknowledge(settings,imported,job,receipt)
                self.assertEqual(updated['pending_metadata_edits'],[{**intent,'path':receipt['target']}])
                expected={**prior,'path':receipt['target']}
                self.assertEqual(updated[alias_intents.ORIGINS],{alias_intents.key(prior['scope'],expected):expected})
                self.assertIs(next(iter(updated[alias_intents.ORIGINS].values()))['provenance'],prior['provenance'])
                if registered:self.assertEqual(updated[source_truth.CURATION]['active']['pins']['song']['path'],receipt['target'])
                self.assertEqual((settings,imported),before)
                replay,again=media.acknowledge(updated,records,job,receipt)
                self.assertEqual((replay,again),(updated,records))
                self.assertIs(replay['pending_metadata_edits'],updated['pending_metadata_edits'])
                self.assertIs(replay[alias_intents.ORIGINS],updated[alias_intents.ORIGINS])

    def test_conversion_metadata_preserves_foreign_and_unrelated_owners(self):
        settings,imported,job,receipt=self.metadata_relocation(registered=True)
        own=settings['pending_metadata_edits'][0]
        foreign={**own,'source':'/foreign/master.db','id':'1'*32}
        unrelated={**own,'local_id':'other','native_id':'43','id':'2'*32,'path':'/synthetic/other.flac'}
        settings['pending_metadata_edits']=[foreign,own,unrelated]
        original=next(iter(settings[alias_intents.ORIGINS].values()))
        foreign_origin={**original,'scope':{**original['scope'],'source':'/foreign/master.db'}}
        foreign_key=alias_intents.key(foreign_origin['scope'],foreign_origin)
        settings[alias_intents.ORIGINS][foreign_key]=foreign_origin
        updated,_records=media.acknowledge(settings,imported,job,receipt)
        self.assertIs(updated['pending_metadata_edits'][0],foreign)
        self.assertIs(updated['pending_metadata_edits'][2],unrelated)
        self.assertIs(updated[alias_intents.ORIGINS][foreign_key],foreign_origin)

    def test_conversion_cannot_rewrite_a_captured_metadata_request_or_conflicting_identity(self):
        for change in ('request','uuid','path','origin-collision','receipt-without-bindings'):
            with self.subTest(change=change):
                settings,imported,job,receipt=self.metadata_relocation(registered=True)
                intent=settings['pending_metadata_edits'][0]
                if change=='request':intent['request']={'immutable':'native request must not be rebound'}
                elif change=='uuid':intent['track_uuid']='00000000-0000-4000-8000-000000000043'
                elif change=='path':intent['path']='/synthetic/independent.flac'
                elif change=='origin-collision':
                    prior=next(iter(settings[alias_intents.ORIGINS].values()))
                    other={**prior,'path':receipt['target'],'automatic':'Independent history'}
                    settings[alias_intents.ORIGINS][alias_intents.key(other['scope'],other)]=other
                else:
                    settings.pop(shared_imports.BINDINGS)
                    receipt['native']=[{**receipt['native'][0],'uuid':'different'}]
                before=deepcopy((settings,imported))
                with self.assertRaises(ValueError):media.acknowledge(settings,imported,job,receipt)
                self.assertEqual((settings,imported),before)

    def test_proved_distinct_native_alias_rebinds_only_its_exact_metadata_origin_and_pin(self):
        settings,imported,job,receipt=self.metadata_relocation(registered=True)
        raw='/synthetic/native-alias/song.flac';receipt['native_paths']={'42':raw}
        settings[shared_imports.BINDINGS][0]['native_path']=raw
        settings[media.METADATA][0]['path']=raw
        prior=next(iter(settings[alias_intents.ORIGINS].values()));origin={**prior,'path':raw}
        settings[alias_intents.ORIGINS]={alias_intents.key(origin['scope'],origin):origin}
        settings[source_truth.CURATION]['active']['pins']['song']['path']=raw
        before=deepcopy((settings,imported))
        updated,records=media.acknowledge(settings,imported,job,receipt)
        self.assertEqual(updated[media.METADATA][0]['path'],receipt['target'])
        self.assertEqual(updated[shared_imports.BINDINGS][0]['native_path'],'')
        self.assertEqual(updated[source_truth.CURATION]['active']['pins']['song']['path'],receipt['target'])
        expected={**origin,'path':receipt['target']}
        self.assertEqual(updated[alias_intents.ORIGINS],{alias_intents.key(origin['scope'],expected):expected})
        self.assertEqual((settings,imported),before)
        self.assertEqual(media.acknowledge(updated,records,job,receipt),(updated,records))
        # An equal canonical path cannot manufacture the absent raw-row proof.
        legacy={k:v for k,v in receipt.items() if k!='native_paths'}
        with self.assertRaisesRegex(ValueError,'unproved path or native alias'):
            media.acknowledge(settings,imported,job,legacy)

    def test_relocation_waits_only_for_affected_immutable_metadata_and_unfinished_frozen_targets(self):
        settings,imported,job,receipt=self.metadata_relocation(registered=True)
        self.assertFalse(media.metadata_relocation_pending(settings,job))
        row=settings[media.METADATA][0];row['request']={'owned':'immutable'}
        self.assertTrue(media.metadata_relocation_pending(settings,job))
        row['local_id']='other';self.assertFalse(media.metadata_relocation_pending(settings,job))
        row['local_id']='song';row['source']='/other/master.db';self.assertFalse(media.metadata_relocation_pending(settings,job))
        settings[media.METADATA]=[]
        scope=dict(source=job['source'],kind='rekordbox-db',library_id=job['library_id'])
        frozen=dict(local_id='song',native_id='42',uuid=job['native'][0]['uuid'],path=job['path'])
        descriptor=dict(scope=scope,order=['selected'],unresolved=[],cursor=0,active=None)
        settings[source_truth.MIGRATION]=descriptor;settings[source_truth.TARGETS]={'selected':frozen}
        self.assertTrue(media.metadata_relocation_pending(settings,job))
        before=deepcopy((settings,imported))
        with self.assertRaisesRegex(ValueError,'captured metadata saves'):media.acknowledge(settings,imported,job,receipt)
        self.assertEqual((settings,imported),before)
        descriptor['cursor']=1;self.assertFalse(media.metadata_relocation_pending(settings,job))
        settings[alias_intents.NEXT]=dict(scope=scope,state='ready',plan={**descriptor,'cursor':0})
        settings[alias_intents.TARGETS]={'selected':frozen}
        self.assertTrue(media.metadata_relocation_pending(settings,job))
        settings[alias_intents.NEXT]['scope']={**scope,'library_id':'456'}
        self.assertFalse(media.metadata_relocation_pending(settings,job))

    def test_malformed_metadata_dependency_preserves_all_ack_inputs(self):
        for malformed in (None,{},[None],[{'local_id':[]} ]):
            with self.subTest(malformed=malformed):
                settings,imported,job,receipt=self.metadata_relocation(registered=True)
                settings[media.METADATA]=malformed
                before=deepcopy((settings,imported))
                with self.assertRaises(ValueError):media.acknowledge(settings,imported,job,receipt)
                self.assertEqual((settings,imported),before)

    def test_binding_relocation_replay_preserves_foreign_and_unrelated_owners(self):
        settings,imported,job,receipt=self.registered_relocation()
        original=settings[shared_imports.BINDINGS][0]
        foreign={**original,'source':'/other/master.db','library_id':'456'}
        unrelated={**original,'local_id':'other','native_id':'43',
                   'native_uuid':'00000000-0000-4000-8000-000000000043','canonical':'/synthetic/other.wav'}
        settings[shared_imports.BINDINGS]+=[foreign,unrelated]
        # The store deduplicates identical physical references.
        job['native'].append(deepcopy(job['native'][0]))
        before=deepcopy((settings,imported))
        updated,records=media.acknowledge(settings,imported,job,receipt)
        self.assertEqual((settings,imported),before)
        self.assertIs(updated[shared_imports.BINDINGS][1],foreign)
        self.assertIs(updated[shared_imports.BINDINGS][2],unrelated)
        replay,again=media.acknowledge(updated,records,job,receipt)
        self.assertEqual((replay,again),(updated,records))
        self.assertIs(replay[shared_imports.BINDINGS][0],updated[shared_imports.BINDINGS][0])

    def test_binding_relocation_refuses_changed_identity_paths_aliases_and_receipts_without_input_mutation(self):
        for change in ('uuid','native','local','path','alias','receipt','missing-receipt','duplicate-ref',
                       'duplicate-binding','target-owner','malformed'):
            with self.subTest(change=change):
                settings,imported,job,receipt=self.registered_relocation()
                binding=settings[shared_imports.BINDINGS][0]
                if change=='uuid':binding['native_uuid']='00000000-0000-4000-8000-000000000043'
                elif change=='native':binding['native_id']='43'
                elif change=='local':binding['local_id']='other'
                elif change=='path':binding['canonical']='/synthetic/third.flac'
                elif change=='alias':binding['native_path']='/synthetic/alias/song.flac'
                elif change=='receipt':receipt['native'][0]['uuid']='00000000-0000-4000-8000-000000000043'
                elif change=='missing-receipt':receipt.pop('native')
                elif change=='duplicate-ref':job['native'].append({**job['native'][0],'uuid':'different'})
                elif change=='duplicate-binding':settings[shared_imports.BINDINGS].append(deepcopy(binding))
                elif change=='target-owner':
                    settings[shared_imports.BINDINGS].append({**binding,'local_id':'other','native_id':'43',
                        'native_uuid':'00000000-0000-4000-8000-000000000043','canonical':receipt['target']})
                else:binding['unexpected']='preserve'
                before=deepcopy((settings,imported))
                with self.assertRaises(ValueError):media.acknowledge(settings,imported,job,receipt)
                self.assertEqual((settings,imported),before)

    def test_same_path_conversion_does_not_reinterpret_saved_binding_or_alias(self):
        settings,imported,job,receipt=self.registered_relocation()
        receipt['target']=job['path'];bindings=settings[shared_imports.BINDINGS]
        bindings[0]['native_path']='/synthetic/alias/song.flac'
        updated,_records=media.acknowledge(settings,imported,job,receipt)
        self.assertIs(updated[shared_imports.BINDINGS],bindings)

    def test_media_failure_after_analysis_rebind_never_changes_originals(self):
        settings,imported,job,receipt=fixture()
        settings['pending_prep_edits'][0]['sha256']='c'*64
        receipt.update(original='/recovery/original.wav',facts=dict(duration=8,sample_rate=44100))
        before=deepcopy((settings,imported))
        with self.assertRaisesRegex(ValueError,'cannot be rebound'):media.acknowledge(settings,imported,job,receipt)
        self.assertEqual((settings,imported),before)

    def test_relocation_does_not_rebind_another_librarys_same_id_and_audio_path(self):
        from uuid import uuid4
        settings,imported,job,receipt=fixture();target='/synthetic/song-converted.wav'
        track=Track('song','Song','',Path(job['path']).as_uri(),imported=True)
        lib=Library({'song':track},[],job['source'],source_library_id=job['library_id'])
        settings[analysis_jobs.KEY]=analysis_jobs.admit([],lib,[track],{})
        settings[shared_imports.KEY]=shared_imports.admit([],lib,[track],dict(kind='collection'),{})
        foreign={}
        for key in (prep_edits.KEY,analysis_jobs.KEY,shared_imports.KEY):
            other=deepcopy(settings[key][0]);other.update(id=str(uuid4()),source='/other/master.db',library_id='456')
            if key==prep_edits.KEY:settings[key]=[other]
            else:settings[key].append(other)
            foreign[key]=other
        receipt.update(target=target,original='/recovery/original.wav',facts=dict(duration=8,sample_rate=44100))
        before=deepcopy((settings,imported))
        updated,_records=media.acknowledge(settings,imported,job,receipt)
        self.assertEqual((settings,imported),before)
        for key,other in foreign.items():
            index=0 if key==prep_edits.KEY else 1
            self.assertIs(updated[key][index],other,key)
            self.assertEqual(updated[key][index],before[0][key][index],key)
        self.assertEqual(updated[analysis_jobs.KEY][0]['path'],target)
        self.assertEqual(updated[shared_imports.KEY][0]['tracks'][0]['path'],target)

    def test_unchanged_media_does_not_rebuild_or_add_namespaces(self):
        settings,imported,job,_receipt=fixture()
        updated,records=media.acknowledge(settings,imported,job,dict(unchanged=True))
        self.assertEqual(updated,settings);self.assertEqual(records,imported)
        self.assertIs(updated['analysis_results'],settings['analysis_results'])
        self.assertIs(records['song'],imported['song'])


if __name__=='__main__':unittest.main()

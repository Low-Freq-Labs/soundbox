"""Historical intent and digest lookup must leave current curation untouched."""
from copy import deepcopy
from dataclasses import asdict
import unittest

from soundbox import analysis,media_conversion_jobs as media,prep_edits,shared_imports,alias_intents,metadata_provenance,source_truth
from soundbox import wave_conversion as wave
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
    def test_read_only_wave_ack_lookup_preserves_current_edits_and_future_namespaces(self):
        settings, imported, job, receipt = fixture()
        settings[wave.KEY] = [receipt]
        intent = dict(id=job['id'], tracks=[dict(id='song',path=job['path'])])
        before = deepcopy((settings, imported, job))
        self.assertEqual(wave.acknowledged(settings,intent), {'song':'b'*64})
        self.assertEqual((settings, imported, job), before)
        self.assertIs(settings['future'], settings['alias'])

    def test_legacy_media_validation_leaves_registered_aliases_and_metadata_untouched(self):
        settings, imported, job, receipt = self.metadata_relocation(registered=True)
        settings[media.KEY]=[job]
        settings[media.DONE]={job['path']:receipt}
        before=deepcopy((settings,imported))
        media.validate(settings[media.KEY])
        self.assertFalse(media.metadata_relocation_pending(settings,job))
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
        self.assertTrue(media.metadata_relocation_pending(settings,job))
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
                with self.assertRaises(ValueError):media.metadata_relocation_pending(settings,job)
                self.assertEqual((settings,imported),before)

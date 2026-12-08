"""Graveyard metadata reads never inspect audio payloads or guess old identities."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import os
import tempfile
import unittest
from unittest import mock

from test_removal_store import fixture,UUID
from soundbox import graveyard
from soundbox.library import Library,Track
from soundbox.rekordbox_write import _connect


class DisposalReceipts(unittest.TestCase):
    def setUp(self):
        self.track=Track('local','Song','','file:///canonical/song.wav',source_native_id='1',
            source_uuid=UUID,source_native_path='/native/alias.wav')
        self.library=Library({'local':self.track},[],'/source/master.db',source_kind='rekordbox-db',source_library_id='123')
        self.record=dict(format=graveyard.DISPOSAL_FORMAT,kind='track-disposal',source='/source/master.db',
            source_kind='rekordbox-db',library_id='123',local_id='local',native_id='1',uuid=UUID,
            path='/canonical/song.wav',native_path='/native/alias.wav',operation_id='generated-disposal',
            trash='/trash/song.wav',kept=False,plan_sha256='a'*64)
        self.settings={graveyard.DISPOSAL_KEY:graveyard.remember_disposal({},self.record)}

    def test_exact_raw_and_canonical_identity_matches_without_filesystem_reads(self):
        with mock.patch.object(Path,'resolve',side_effect=AssertionError('GUI path resolution')), \
                mock.patch.object(Path,'stat',side_effect=AssertionError('GUI stat')), \
                mock.patch.object(Path,'open',side_effect=AssertionError('GUI audio read')):
            self.assertEqual(graveyard.disposed_ids(self.library,self.settings,{'local'}),{'local'})

    def test_changed_scope_native_identity_or_either_path_does_not_inherit_disposal(self):
        for field in ('source','kind','library_id','local_id','native_id','uuid','canonical','raw','imported','issue'):
            with self.subTest(field=field):
                library=self.library;track=self.track;issues={}
                if field=='source':library=replace(library,source='/other/master.db')
                elif field=='kind':library=replace(library,source_kind='xml')
                elif field=='library_id':library=replace(library,source_library_id='456')
                elif field=='local_id':track=replace(track,track_id='other-local')
                elif field=='native_id':track=replace(track,source_native_id='2')
                elif field=='uuid':track=replace(track,source_uuid='another UUID')
                elif field=='canonical':track=replace(track,location_uri='file:///canonical/replacement.wav')
                elif field=='raw':track=replace(track,source_native_path='/native/replacement.wav')
                elif field=='imported':track=replace(track,imported=True)
                else:issues={'local':'Identity is unresolved'}
                library=replace(library,tracks_by_id={track.track_id:track},source_binding_issues=issues)
                self.assertEqual(graveyard.disposed_ids(library,self.settings,{'local','other-local'},verified=True),set())

    def test_raw_only_reader_uses_exact_captured_native_spelling_without_guessing_alias_resolution(self):
        track=replace(self.track,location_uri='file:///native/alias.wav',source_native_path='')
        library=replace(self.library,tracks_by_id={'local':track})
        with mock.patch.object(Path,'resolve',side_effect=AssertionError('No alias inference')):
            self.assertEqual(graveyard.disposed_ids(library,self.settings,{'local'}),{'local'})

    def test_absent_native_row_requires_its_current_known_curation_pin(self):
        from soundbox import source_truth
        library=replace(self.library,tracks_by_id={});settings=deepcopy(self.settings)
        settings[source_truth.CURATION]=dict(format='soundbox-source-truth-v1',active=dict(
            scope=source_truth.scope(library),pins={'local':dict(native_id='1',uuid=UUID,path='/native/alias.wav')}),partitions={})
        self.assertEqual(graveyard.disposed_ids(library,settings,{'local'}),{'local'})
        settings[source_truth.CURATION]['active']['scope']['source']='/other/master.db'
        self.assertEqual(graveyard.disposed_ids(library,settings,{'local'}),set())
        settings[source_truth.CURATION]['active']['scope']=source_truth.scope(library)
        settings[source_truth.CURATION]['active']['pins']['local']['uuid']='replaced'
        self.assertEqual(graveyard.disposed_ids(library,settings,{'local'}),set())

    def test_receipt_retention_recomputes_pin_dependent_suppression(self):
        from soundbox import source_truth
        library=replace(self.library,tracks_by_id={});settings=deepcopy(self.settings)
        settings[source_truth.CURATION]=dict(format='soundbox-source-truth-v1',active=dict(
            scope=source_truth.scope(library),pins={'local':dict(native_id='1',uuid=UUID,path='/native/alias.wav')}),partitions={})
        settings[graveyard.PRESENTATION_KEY]=graveyard.prepare_presentation(library,library,settings,{'local'},imported={})
        self.assertTrue(graveyard.presentation_matches(library,settings,{'local'},imported={}))
        settings[source_truth.CURATION]['active']['pins']={}
        self.assertFalse(graveyard.presentation_matches(library,settings,{'local'},imported={}))
        self.assertEqual(graveyard.disposed_ids(library,settings,{'local'}),set())

    def test_removed_registered_import_needs_exact_observed_pin_binding_and_saved_path(self):
        from soundbox import shared_imports,source_truth
        binding=dict(source=str(self.library.source),library_id='123',local_id='local',native_id='1',
                     native_uuid=UUID,canonical='/canonical/song.wav',native_path='/native/alias.wav')
        settings={**deepcopy(self.settings),shared_imports.BINDINGS:[binding]}
        settings[source_truth.CURATION]=dict(format='soundbox-source-truth-v1',active=dict(
            scope=source_truth.scope(self.library),pins={'local':dict(native_id='1',uuid=UUID,path='/native/alias.wav')}),partitions={})
        imported={'local':{'path':'/canonical/song.wav'}}
        library=shared_imports.project(replace(self.library,tracks_by_id={}),[binding],unavailable={})
        self.assertIn('local',library.source_binding_issues)
        self.assertEqual(graveyard.disposed_ids(library,settings,{'local'},verified=True,imported=imported),{'local'})
        for change in ('no-pin','binding','duplicate','relink','unknown-issue','native-alias','uuid-alias'):
            with self.subTest(change=change):
                candidate=deepcopy(settings);records=deepcopy(imported);fresh=deepcopy(library)
                if change=='no-pin':candidate[source_truth.CURATION]['active']['pins']={}
                elif change=='binding':candidate[shared_imports.BINDINGS][0]['native_path']='/different/raw.wav'
                elif change=='duplicate':candidate[shared_imports.BINDINGS]*=2
                elif change=='relink':records['local']['path']='/newer/relinked.wav'
                elif change=='unknown-issue':fresh.source_binding_issues['unknown']='unresolved'
                else:
                    alias=replace(self.track,track_id='other',source_native_id='1' if change=='native-alias' else '99')
                    fresh.tracks_by_id['other']=alias
                self.assertEqual(graveyard.disposed_ids(fresh,candidate,{'local'},verified=True,imported=records),set())

    def test_unregistered_import_needs_its_own_exact_local_path_without_inventing_uuid(self):
        record={**self.record,'local_id':'sb-import','native_id':'sb-import','uuid':'',
                'path':'/canonical/import.wav','native_path':'/canonical/import.wav'}
        settings={graveyard.DISPOSAL_KEY:graveyard.remember_disposal({},record)}
        track=Track('sb-import','Import','','file:///canonical/import.wav',imported=True)
        library=replace(self.library,tracks_by_id={'sb-import':track})
        self.assertEqual(graveyard.disposed_ids(library,settings,{'sb-import'}),{'sb-import'})
        library=replace(library,tracks_by_id={'sb-import':replace(track,imported=False)})
        self.assertEqual(graveyard.disposed_ids(library,settings,{'sb-import'}),set())

    def test_native_absence_receipt_needs_current_verification_and_yields_to_reappearing_identity(self):
        record={key:value for key,value in self.record.items() if key in
                {'format','kind','source','source_kind','library_id','local_id','native_id'}}
        record.update(kind='unresolved-entry-dismissal',local_id='absent',native_id='42',
                      proof=dict(kind='native-absent-snapshot',database_sha256='b'*64))
        settings={graveyard.DISPOSAL_KEY:graveyard.remember_disposal({},record)}
        self.assertEqual(graveyard.disposed_ids(self.library,settings,{'absent'},verified=True),{'absent'})
        self.assertEqual(graveyard.disposed_ids(self.library,settings,{'absent'},verified=False),set())
        for identity,native_id in (('absent','9'),('other-logical','42')):
            track=replace(self.track,track_id=identity,source_native_id=native_id)
            library=replace(self.library,tracks_by_id={identity:track})
            self.assertEqual(graveyard.disposed_ids(library,settings,{'absent'},verified=True),set())
        legacy={key:record[key] for key in ('kind','source','library_id','native_id','proof')}
        settings[graveyard.DISPOSAL_KEY]={'absent':legacy}
        self.assertEqual(graveyard.disposed_ids(self.library,settings,{'absent'},verified=True),{'absent'})
        library=replace(self.library,source='/other/master.db')
        self.assertEqual(graveyard.disposed_ids(library,settings,{'absent'},verified=True),set())
        for marker in ('future-format',None,{}):
            with self.subTest(format=marker):
                settings[graveyard.DISPOSAL_KEY]={'absent':{**legacy,'format':marker}}
                before=deepcopy(settings)
                self.assertEqual(graveyard.disposed_ids(self.library,settings,{'absent'},verified=True),set())
                self.assertEqual(settings,before)

    def test_scoped_receipts_coexist_with_legacy_without_mutation_or_attribution(self):
        legacy={'path':self.record['path'],'operation_id':'unknown source'};before={'local':legacy}
        first=graveyard.remember_disposal(before,self.record)
        second=graveyard.remember_disposal(first,{**self.record,'source':'/other/master.db','library_id':'456'})
        self.assertEqual(before,{'local':legacy});self.assertIs(second['local'],legacy)
        self.assertEqual(len(second),3)
        self.assertEqual(graveyard.disposed_ids(self.library,{graveyard.DISPOSAL_KEY:before},{'local'}),set())
        self.assertEqual(graveyard.remember_disposal(second,self.record),second)
        self.assertEqual(graveyard.disposed_ids(self.library,{graveyard.DISPOSAL_KEY:second},{'local'}),{'local'})

    def test_invalid_or_unknown_history_cannot_veto_rows_and_refused_append_preserves_input(self):
        for values in ([],{'local':None},{'local':{'path':self.record['path']}},
                       {'future':{**self.record,'format':'future-format'}}):
            before=deepcopy(values)
            self.assertEqual(graveyard.disposed_ids(self.library,{graveyard.DISPOSAL_KEY:values},{'local'}),set())
            self.assertEqual(values,before)
        for change in ({'native_path':None},{'format':'future-format'},{'plan_sha256':'bad'}):
            before=deepcopy(self.settings)
            with self.assertRaises(ValueError):graveyard.remember_disposal(self.settings[graveyard.DISPOSAL_KEY],{**self.record,**change})
            self.assertEqual(self.settings,before)

    def test_malformed_scope_or_local_identity_is_rejected_without_membership_type_errors(self):
        for field in ('source','source_kind','library_id','local_id'):
            for value in (None,[],{},42):
                with self.subTest(field=field,value=value):
                    settings={graveyard.DISPOSAL_KEY:{'malformed':{**self.record,field:value}}}
                    before=deepcopy(settings)
                    self.assertEqual(graveyard.disposed_ids(self.library,settings,{'local'}),set())
                    self.assertEqual(settings,before)

    def test_current_candidate_still_requires_its_exact_record_key_after_scope_prefilter(self):
        for field,value in (('operation_id','tampered-operation'),('source','/other/master.db')):
            with self.subTest(field=field):
                record={**self.record,field:value}
                key=graveyard.disposal_key(record)
                if field=='source':record['source']=self.record['source']  # relabel a foreign record as current
                else:record['operation_id']='changed-again'
                settings={graveyard.DISPOSAL_KEY:{key:record}}
                self.assertEqual(graveyard.disposed_ids(self.library,settings,{'local'}),set())


class GraveyardCatalog(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
        self.source,self.audio,_,_=fixture(self.root);self.db=self.source/'master.db'
        conn=_connect(self.db)
        try:
            for table,field in (('djmdArtist','Name'),('djmdAlbum','Name'),('djmdGenre','Name'),('djmdKey','ScaleName')):
                conn.execute('CREATE TABLE '+table+'(ID TEXT PRIMARY KEY,'+field+' TEXT)')
            conn.execute("INSERT INTO djmdArtist VALUES ('7','Artist')")
            conn.execute("UPDATE djmdContent SET ArtistID='7',BPM=14000,Length=61,Title='Known title' WHERE ID='1'")
        finally:conn.close()

    def catalog(self,ids=('1',),**kw):return graveyard.catalog(self.db,'123',ids,**kw)

    def test_current_and_tombstoned_native_rows_supply_exact_info_without_opening_audio(self):
        original=Path.open
        def guard(path,*args,**kw):
            if path==self.audio:raise AssertionError('No audio reads for storage or info')
            return original(path,*args,**kw)
        with mock.patch.object(Path,'open',guard):rows=self.catalog()
        row=rows['1'];self.assertEqual(row['display']['artist'],'Artist');self.assertEqual(row['display']['time'],'1:01')
        self.assertEqual(row['display']['bpm'],'140.00');self.assertEqual(row['size'],self.audio.stat().st_size)
        self.assertEqual(row['proof']['kind'],'native-read-snapshot');self.assertEqual(row['references'][0]['id'],'1')
        conn=_connect(self.db)
        try:conn.execute("UPDATE djmdContent SET rb_local_deleted=1 WHERE ID='1'")
        finally:conn.close()
        row=self.catalog()['1'];self.assertFalse(row['native']['active']);self.assertEqual(row['references'],[])

    def test_missing_raw_alias_keeps_worker_prepared_canonical_path_without_approving_a_file(self):
        raw=str(self.root)+'/./missing.wav'
        conn=_connect(self.db)
        try:conn.execute("UPDATE djmdContent SET FolderPath=? WHERE ID='1'",(raw,))
        finally:conn.close()
        row=self.catalog()['1']
        self.assertEqual(row['path'],raw)
        self.assertEqual(row['canonical'],str(self.root/'missing.wav'))
        self.assertFalse(row['exists']);self.assertNotIn('epoch',row)

    def test_historical_reference_recovers_numeric_row_but_wrong_library_or_uuid_cannot_replace_identity(self):
        entry=self.catalog()['1'];history=dict(id='1',uuid=UUID,path=str(self.audio),source=str(self.db),library_id='123',
            display=entry['display'],proof=entry['proof'])
        wrong=deepcopy(history);wrong['uuid']='changed'
        self.assertIn('identity changed',self.catalog(remembered={'1':wrong})['1']['error'])
        conn=_connect(self.db)
        try:conn.execute("DELETE FROM djmdContent WHERE ID='1'")
        finally:conn.close()
        row=self.catalog(remembered={'1':history})['1'];self.assertEqual(row['display']['title'],'Known title')
        self.assertEqual(row['proof'],entry['proof']);self.assertTrue(row['exists']);self.assertFalse(row['native']['active'])
        wrong=deepcopy(history);wrong['library_id']='456'
        row=self.catalog(remembered={'1':wrong})['1'];self.assertFalse(row['path']);self.assertNotIn('display',row)

    def test_totals_deduplicate_aliases_and_hardlinks_and_distinguish_missing_and_unknown(self):
        alias=self.root/'alias';alias.symlink_to(self.root,target_is_directory=True)
        hard=self.root/'hard.wav';os.link(self.audio,hard)
        imported={'alias':dict(path=str(alias/self.audio.name)),'hard':dict(path=str(hard)),
            'missing':dict(path=str(self.root/'missing.wav'))}
        rows=self.catalog(('1','alias','hard','missing','unknown'),imported=imported)
        total=graveyard.totals(rows);self.assertEqual(total['files'],1);self.assertEqual(total['size'],self.audio.stat().st_size)
        self.assertEqual((total['unavailable'],total['unresolved']),(1,1));self.assertEqual(rows['hard']['links'],2)
        self.assertEqual(rows['alias']['references'][0]['id'],'1');self.assertEqual(graveyard.totals(rows,['missing'])['files'],0)

    def test_binding_maps_logical_track_and_source_mismatch_cannot_rebind_it(self):
        binding=dict(source=str(self.db),library_id='123',local_id='sb-import',native_id='1',native_uuid=UUID)
        row=self.catalog(('sb-import',),bindings=[binding])['sb-import'];self.assertEqual(row['native_id'],'1')
        self.assertTrue(row['exists'])
        binding['native_uuid']='00000000-0000-4000-8000-000000000099'
        self.assertFalse(self.catalog(('sb-import',),bindings=[binding])['sb-import']['path'])
        binding['native_uuid']=UUID
        self.assertFalse(self.catalog(('sb-import',),bindings=[binding,binding])['sb-import']['path'])
        binding['source']='different'
        self.assertFalse(self.catalog(('sb-import',),bindings=[binding])['sb-import']['path'])

    def test_cancellation_and_foreign_library_stop_read_only_scan(self):
        with self.assertRaisesRegex(RuntimeError,'cancelled'):self.catalog(should_cancel=lambda:True)
        with self.assertRaisesRegex(ValueError,'library changed'):graveyard.catalog(self.db,'456',('1',))

    def test_unknown_native_id_has_absence_proof_but_no_guessed_path(self):
        entry=self.catalog(('999',))['999']
        self.assertTrue(entry['native_absent']);self.assertEqual(entry['path'],'')
        self.assertEqual(entry['proof']['kind'],'native-absent-snapshot')
        self.assertEqual(len(entry['proof']['database_sha256']),64)

    def test_imported_only_library_retains_information_without_native_source(self):
        row=graveyard.catalog(None,None,['local'],imported={'local':dict(path=str(self.audio),time=60)})['local']
        self.assertEqual(row['display']['time'],'1:00');self.assertTrue(row['exists']);self.assertFalse(row['native']['active'])

"""Bounded portable historical identities remain evidence for their exact source."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from soundbox import graveyard_history as history
from soundbox.state_io import atomic_bytes


def document(*,source='/unavailable/library/master.db',library='library',local='local',native='1'):
    row=dict(id=native,uuid='00000000-0000-4000-8000-000000000001',path='/unavailable/music/song.wav',
        source=source,library_id=library,display=dict(title='Remembered',artist='Artist',size=123),
        proof=dict(kind='native-read-snapshot',database_sha256='a'*64,row_sha256='b'*64))
    return dict(format=history.FORMAT,source=source,library_id=library,tracks={local:row})


class HistoricalIdentityEvidence(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.document=document();self.path=self.root/history.filename(self.document['source'],self.document['library_id'])

    def test_round_trip_preserves_complete_record_and_missing_legacy_proof_without_source_access(self):
        for proof in ('missing',{},dict(kind='native-absent-snapshot',database_sha256='a'*64),
                dict(kind='native-only-removal-plan',operation_id='original-operation'),self.document['tracks']['local']['proof']):
            with self.subTest(proof=proof):
                value=deepcopy(self.document)
                if proof=='missing':value['tracks']['local'].pop('proof')
                else:value['tracks']['local']['proof']=proof
                with mock.patch.object(Path,'resolve',side_effect=AssertionError('No historical source resolution')):
                    raw=history.encode(value);self.path.write_bytes(raw)
                    observed,parsed=history.read(self.path)
                self.assertEqual((observed,parsed),(raw,value))

    def test_wrong_scope_or_record_shape_is_refused_without_source_io(self):
        variants=[]
        for key,value in (('format','future'),('source','relative/master.db'),('library_id','other'),('tracks',[])):
            changed=deepcopy(self.document);changed[key]=value;variants.append(changed)
        for key,value in (('source','/another/master.db'),('library_id','other'),('path','relative.wav'),
                ('uuid',''),('display',{'title':[]}),('proof',None),('proof',{'kind':[]}),
                ('proof',{'kind':'native-read-snapshot','database_sha256':'z'*64,'row_sha256':'b'*64}),
                ('proof',{'kind':'future'}),('display',{'title':'A','size':float('nan')})):
            changed=deepcopy(self.document);changed['tracks']['local'][key]=value;variants.append(changed)
        with mock.patch('os.open',side_effect=AssertionError('Shape validation never opens source/audio')):
            for value in variants:
                with self.subTest(value=value),self.assertRaises(ValueError):history.validate(value,name=self.path.name)

    def test_retained_native_row_legacy_provenance_remains_opaque_and_has_no_absence_authority(self):
        from soundbox.graveyard import _absence_proof
        proof=dict(kind='retained-exact-native-row',provenance='/retired/diagnostics/analysis-rows.json',row_sha256='c'*64)
        value=deepcopy(self.document);value['tracks']['local']['proof']=proof
        with mock.patch.object(Path,'resolve',side_effect=AssertionError('Never resolve retained diagnostic paths')):
            raw=history.encode(value);self.path.write_bytes(raw)
            self.assertEqual(history.read(self.path),(raw,value))
            self.assertEqual(history.merge(value,deepcopy(value)),value)
        self.assertFalse(_absence_proof(proof))
        self.assertNotIn('database_sha256',proof)
        for changes in ({'provenance':'relative.json'},{'provenance':''},{'provenance':'/bad\0name'},
                        {'row_sha256':'z'*64},{'row_sha256':'a'*63},{'kind':'retained-other-row'},
                        {'database_sha256':'d'*64}):
            changed=deepcopy(value);changed['tracks']['local']['proof']={**proof,**changes}
            with self.subTest(changes=changes),self.assertRaises(ValueError):history.validate(changed,name=self.path.name)

    def test_read_refuses_duplicate_keys_wrong_name_nested_occupants_and_links(self):
        raw=history.encode(self.document)
        self.path.write_bytes(raw[:-1]+b',"tracks":{}}')
        with self.assertRaisesRegex(ValueError,'duplicate'):history.read(self.path)
        self.path.write_bytes(raw);wrong=self.root/'other.json';self.path.rename(wrong)
        with self.assertRaisesRegex(ValueError,'filename'):history.directory(self.root)
        wrong.unlink();(self.root/'nested').mkdir()
        with self.assertRaises(ValueError):history.directory(self.root)
        (self.root/'nested').rmdir()
        outside=self.root/'unrelated.json'
        outside.write_bytes(raw)
        self.path.symlink_to(outside)
        with self.assertRaises(ValueError):history.read(self.path)
        self.assertEqual(outside.read_bytes(),raw)
        self.path.unlink();linked=self.root/'redirect';linked.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):history.directory(linked)

    def test_sparse_oversize_file_and_in_memory_archive_are_bounded(self):
        with self.path.open('wb') as stream:stream.truncate(history.MAX_BYTES+1)
        with self.assertRaisesRegex(ValueError,'bounded'):history.read(self.path)
        value=deepcopy(self.document);value['tracks']['local']['display']['comments']='x'*history.MAX_BYTES
        with self.assertRaisesRegex(ValueError,'4 MiB'):history.encode(value)

    def test_directory_capture_bounds_aggregate_size_and_file_count(self):
        raw=history.encode(self.document);self.path.write_bytes(raw)
        with mock.patch.object(history,'MAX_TOTAL_BYTES',len(raw)-1),self.assertRaisesRegex(ValueError,'64 MiB'):
            history.directory(self.root)
        with mock.patch.object(history,'MAX_FILES',0),self.assertRaisesRegex(ValueError,'Too many'):
            history.directory(self.root)

    def test_named_file_replacement_during_capture_rejects_even_equal_bytes(self):
        raw=history.encode(self.document);self.path.write_bytes(raw);calls=0;lstat=Path.lstat
        def observe(path,*args,**kwargs):
            nonlocal calls
            if path==self.path:
                calls+=1
                if calls==2:atomic_bytes(self.path,raw)
            return lstat(path,*args,**kwargs)
        with mock.patch.object(Path,'lstat',observe),self.assertRaisesRegex(ValueError,'changed'):
            history.read(self.path)
        self.assertEqual(self.path.read_bytes(),raw)

    def test_merge_preserves_disjoint_rows_and_refuses_unequal_overlapping_evidence(self):
        other=document(local='other',native='2')
        combined=history.merge(self.document,other)
        self.assertEqual(combined['tracks'],{**self.document['tracks'],**other['tracks']})
        self.assertEqual(history.merge(self.document,deepcopy(self.document)),self.document)
        for field,value in (('uuid','different'),('path','/another/song.wav'),('proof',{}),
                ('display',{'title':'Different'})):
            with self.subTest(field=field):
                changed=deepcopy(self.document);changed['tracks']['local'][field]=value
                before=deepcopy(self.document)
                with self.assertRaisesRegex(ValueError,'conflict'):history.merge(self.document,changed)
                self.assertEqual(self.document,before)
        with self.assertRaisesRegex(ValueError,'scopes'):history.merge(self.document,document(library='other'))

    def test_missing_and_empty_legacy_proof_coalesce_without_rewriting_either_record(self):
        missing=deepcopy(self.document);missing['tracks']['local'].pop('proof')
        empty=deepcopy(missing);empty['tracks']['local']['proof']={}
        self.assertEqual(history.merge(missing,empty),missing)
        self.assertEqual(history.merge(empty,missing),empty)

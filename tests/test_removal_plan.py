"""Early selection approval binds exact cached identities, never newer files."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest
from unittest import mock

from soundbox.library import Library,Track
from soundbox import rekordbox_removal_plan as plan
from soundbox.rekordbox_write import ConflictError,WriteProofError


def fixture():
    path='/synthetic/song.wav';uid='00000000-0000-4000-8000-000000000001'
    library=Library({'local':Track('local','Song','Artist','file://'+path,
        source_native_id='1',source_uuid=uid)},[],Path('/synthetic/master.db'),
        source_kind='rekordbox-db',source_library_id='123')
    entries={'local':dict(id='local',native_id='1',native=dict(uuid=uid,active=True),
        path=path,canonical=path,exists=True,epoch=[1,2,7,4,5],size=7,
        display=dict(title='Song',artist='Artist'))}
    approved=plan.selection_approval(library,['local'],entries)
    selected=dict(id='local',native_id='1',uuid=uid,native_path=path,path=path,
        missing=False,native_active=True,keep_file=False)
    prepared=dict(authority=dict(database=str(library.source),library_id='123'),
        selections=[selected],audio=[dict(path=path,size=7,epoch=[1,2,7,4,5],sha256='a'*64)])
    return library,entries,approved,prepared


class SelectionApproval(unittest.TestCase):
    def test_capture_uses_only_prepared_values_and_detaches_mutable_rows(self):
        library,entries,_,_=fixture()
        with mock.patch.object(Path,'resolve',side_effect=AssertionError('No path resolution')), \
                mock.patch.object(Path,'stat',side_effect=AssertionError('No filesystem observation')), \
                mock.patch.object(Path,'open',side_effect=AssertionError('No file reads')):
            approved=plan.selection_approval(library,['local'],entries)
        entries['local']['epoch'][1]=99;entries['local']['display']['title']='Newer'
        self.assertEqual(approved['selections'][0]['epoch'],[1,2,7,4,5])
        self.assertEqual(approved['selections'][0]['display']['title'],'Song')

    def test_native_identity_or_exact_raw_path_change_cannot_be_captured_from_older_display(self):
        library,entries,_,_=fixture();track=library.tracks_by_id['local']
        for changed in (replace(track,source_native_id='2'),
                replace(track,source_uuid='00000000-0000-4000-8000-000000000002'),
                replace(track,source_native_path='/synthetic/./song.wav')):
            with self.subTest(changed=changed),self.assertRaises(ConflictError):
                plan.selection_approval(replace(library,tracks_by_id={'local':changed}),['local'],entries)

    def test_explicit_marker_and_closed_physical_identity_are_required(self):
        _,_,approved,_=fixture()
        changes=(lambda x:x.pop('format'),lambda x:x.update(format='legacy'),
            lambda x:x['selections'][0].update(epoch=None),
            lambda x:x['selections'][0].update(epoch=[True,2,7,4,5]),
            lambda x:x['selections'][0].update(size=8),
            lambda x:x['selections'].append(deepcopy(x['selections'][0])))
        for change in changes:
            candidate=deepcopy(approved);change(candidate)
            with self.subTest(candidate=candidate),self.assertRaises(WriteProofError):
                plan.validate_selection_approval(candidate)

    def test_unresolved_row_explicitly_approves_no_file_or_newly_found_path(self):
        library,entries,_,_=fixture();entries['unknown']=dict(id='unknown',path='',error='No verified path')
        approval=plan.selection_approval(library,['local','unknown'],entries)
        unknown=approval['selections'][1]
        self.assertFalse(unknown['resolved']);self.assertFalse(unknown['exists'])
        self.assertEqual(unknown['path'],'');self.assertIsNone(unknown['epoch'])
        _,_,_,prepared=fixture();self.assertIs(plan.verify_approved_plan(approval,prepared),prepared)
        prepared['selections'].append({**prepared['selections'][0],'id':'unknown'})
        with self.assertRaises(ConflictError):plan.verify_approved_plan(approval,prepared)

    def test_fresh_preparation_matches_exact_source_selected_identity_and_physical_identity(self):
        _,_,approved,prepared=fixture()
        original=deepcopy((approved,prepared))
        self.assertIs(plan.verify_approved_plan(approved,prepared),prepared)
        self.assertEqual((approved,prepared),original)
        for field,value in (('id','other'),('native_id','2'),('uuid','new-native'),
                ('native_path','/synthetic/./song.wav'),('path','/synthetic/other.wav'),
                ('missing',True),('native_active',False)):
            changed=deepcopy(prepared);changed['selections'][0][field]=value
            with self.subTest(field=field),self.assertRaises(ConflictError):
                plan.verify_approved_plan(approved,changed)
        for field,value in (('database','/other/master.db'),('library_id','other')):
            changed=deepcopy(prepared);changed['authority'][field]=value
            with self.subTest(field=field),self.assertRaises(ConflictError):
                plan.verify_approved_plan(approved,changed)

    def test_same_path_replaced_audio_or_any_epoch_drift_is_never_newly_approved(self):
        _,_,approved,prepared=fixture()
        for index in range(5):
            changed=deepcopy(prepared);changed['audio'][0]['epoch'][index]+=1
            with self.subTest(epoch_field=index),self.assertRaises(ConflictError):
                plan.verify_approved_plan(approved,changed)
        changed=deepcopy(prepared);changed['audio'][0]['size']+=1
        with self.assertRaises(ConflictError):plan.verify_approved_plan(approved,changed)

    def test_missing_file_appearing_after_confirmation_is_not_authorized(self):
        _,_,approved,prepared=fixture()
        approved['selections'][0].update(exists=False,epoch=None)
        with self.assertRaises(ConflictError):plan.verify_approved_plan(approved,prepared)
        prepared['selections'][0]['missing']=True;prepared['audio']=[]
        self.assertIs(plan.verify_approved_plan(approved,prepared),prepared)

    def test_fresh_shared_reference_may_keep_more_files_without_broadening_trash(self):
        _,_,approved,prepared=fixture()
        prepared['selections'][0]['keep_file']=True;prepared['audio']=[]
        self.assertIs(plan.verify_approved_plan(approved,prepared),prepared)
        prepared['audio']=[dict(path='/synthetic/unselected.wav',epoch=[1,2,7,4,5],size=7)]
        with self.assertRaises(ConflictError):plan.verify_approved_plan(approved,prepared)


if __name__=='__main__':unittest.main()

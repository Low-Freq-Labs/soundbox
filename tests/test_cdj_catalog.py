"""Pure catalog reconciliation preserves native identities and ambiguity guards."""
from copy import deepcopy
from pathlib import PurePosixPath
from types import SimpleNamespace
import unittest
import unicodedata

from soundbox.cdj_catalog import current_baseline
from soundbox.cdj_export import _stable_id
from soundbox.cdj_incremental import _catalog,_placements,referenced_files,unreferenced_files
from soundbox.library import Library, Playlist, Track


def song(identity, source, master=42):
    return dict(id=str(identity),source_id=source,master_db_id=master,
                audio=f'/Contents/{identity}.wav',analysis='',artwork='')


def playlist(identity, title, members=(), *, parent=0, folder=False, source=None):
    row=dict(id=str(identity),parent=str(parent),title=title,folder=folder,
             entries=[(str(t),f'/Contents/{t}.wav') for t in members])
    if source is not None:
        row['source_id']=source
    return row


def baseline(playlists, tracks=()):
    return dict(db_id=42,selection=[],files={},view=dict(playlists=playlists,track_rows=list(tracks)),
                foreign_playlists=[int(p['id']) for p in playlists if 'source_id' not in p],
                next_playlist_id=100,next_track_id=100)


class CdjCatalogTests(unittest.TestCase):
    def library(self, playlists):
        tracks={str(i):Track(str(i),f'Track {i}','Fixture',f'file:///synthetic/{i}.wav') for i in (1,2)}
        return Library(tracks,playlists,'synthetic.db',source_library_id='42')

    def catalog(self, jobs, previous):
        before=deepcopy(previous)
        result=_catalog(self.library(jobs),jobs,previous,(),True)
        self.assertEqual(previous,before)
        return result

    def test_native_playlist_and_folder_adoption_keeps_ids_order_and_duplicates(self):
        job=Playlist('Set',['Folder'],keys=['2','1','2'],pid='native')
        previous=baseline([playlist(10,'Folder',folder=True),playlist(11,'Set',[1,2],parent=10)],
                          [song(1,1),song(2,2)])
        result=self.catalog([job],previous)
        self.assertEqual(result['nodes'],[
            dict(id=10,parent=0,name='Folder',folder=True,tracks=[]),
            dict(id=11,parent=10,name='Set',folder=False,tracks=[2,1,2])])
        self.assertEqual(result['next_playlist'],100)

    def test_unique_selected_name_replaces_old_members_without_touching_ambiguous_peers(self):
        jobs=[Playlist('Foreign recording',[],keys=['2'],pid='b')]
        previous=baseline([playlist(10,'Ambiguous',[1]),playlist(11,'Ambiguous',[1]),
                           playlist(12,'Foreign recording',[3])],[song(1,1),song(3,2,master=77)])
        result=self.catalog(jobs,previous)
        nodes={n['id']:n for n in result['nodes']}
        self.assertEqual(nodes[10]['tracks'],[1])
        self.assertEqual(nodes[11]['tracks'],[1])
        self.assertEqual(nodes[12]['tracks'],[100])
        self.assertNotIn(100,nodes)
        self.assertNotIn(101,nodes)
        self.assertEqual(result['touched_nodes'],{12})

    def test_ambiguous_same_folder_names_refuse_without_allocating_or_changing_prior_catalog(self):
        jobs=[Playlist('Ambiguous',[],keys=['1'],pid='a')]
        previous=baseline([playlist(10,'Ambiguous',[1]),playlist(11,'Ambiguous',[1])],[song(1,1)])
        before=deepcopy(previous)
        with self.assertRaisesRegex(ValueError,'Ambiguous same-name CDJ playlist in the destination folder'):
            self.catalog(jobs,previous)
        self.assertEqual(previous,before)

    def test_moved_binding_is_removed_from_old_name_candidates(self):
        renamed=Playlist('Renamed',[],keys=['1'],pid='renamed')
        replacement=Playlist('Original',[],keys=['2'],pid='new')
        previous=baseline([playlist(10,'Original',[1],source=_stable_id('playlist:renamed'))],
                          [song(1,1),song(2,2)])
        # A previously bound native row can still be listed as foreign by an
        # older inventory. Reconciliation must use its current name/parent.
        previous['foreign_playlists']=[10]
        result=self.catalog([renamed,replacement],previous)
        nodes={n['id']:n for n in result['nodes']}
        self.assertEqual(nodes[10]['name'],'Renamed')
        self.assertEqual(nodes[100]['name'],'Original')

    def test_selected_id_does_not_replace_a_different_classic_record(self):
        job=Playlist('Set',[],keys=['1'],pid='selected')
        previous=baseline([], [song(1,1)])
        previous['view']['classic_track_rows']=[song(1,2,master=77)]
        result=self.catalog([job],previous)
        self.assertEqual(result['by_source'][1],100)
        self.assertEqual(result['nodes'][0]['tracks'],[100])

    def test_unrelated_old_conflict_cannot_erase_the_chosen_valid_source_binding(self):
        job=Playlist('Set',[],keys=['1'],pid='selected')
        previous=baseline([],[song(1,1),song(9,1)])
        previous['view']['classic_track_rows']=[song(1,2,77),song(9,1)]
        result=self.catalog([job],previous)
        self.assertEqual(result['by_source'][1],9)
        self.assertEqual(result['nodes'][0]['tracks'],[9])

    def test_chosen_conflicting_source_binding_still_allocates_fresh_instead_of_guessing_a_peer(self):
        job=Playlist('Set',[],keys=['1'],pid='selected')
        previous=baseline([],[song(9,1),song(1,1)])
        previous['view']['classic_track_rows']=[song(1,2,77),song(9,1)]
        result=self.catalog([job],previous)
        self.assertEqual(result['by_source'][1],100)
        self.assertEqual(result['nodes'][0]['tracks'],[100])

    def test_allocation_reserves_classic_only_track_and_playlist_ids(self):
        native=SimpleNamespace(catalog=dict(track_rows=[song(1,1)],playlists=[],
            classic_track_rows=[song(7000,2,77)],classic_playlists=[playlist(8000,'Classic only')]),files=())
        result=current_baseline(native,None,42)
        self.assertEqual(result['next_track_id'],7001)
        self.assertEqual(result['next_playlist_id'],8001)

    def test_ambiguous_native_track_ids_refuse_without_mutating_current_or_historical_owners(self):
        for key in ('track_rows','classic_track_rows'):
            with self.subTest(catalog=key):
                view=dict(track_rows=[song(1,1)],classic_track_rows=[],playlists=[])
                view[key]=[song(7,17),song(7,18)]
                native=SimpleNamespace(catalog=view,files=());previous=baseline([])
                before=deepcopy((view,previous))
                with self.assertRaisesRegex(ValueError,'Ambiguous CDJ track identities') as refusal:
                    current_baseline(native,previous,42)
                self.assertTrue(str(refusal.exception).endswith('Device Library Plus' if key=='track_rows' else 'Device Library'))
                self.assertEqual((view,previous),before)

    def test_ambiguous_native_playlist_ids_refuse_without_mutating_current_or_historical_owners(self):
        for key in ('playlists','classic_playlists'):
            with self.subTest(catalog=key):
                view=dict(track_rows=[song(1,1)],classic_track_rows=[],playlists=[])
                view[key]=[playlist(7,'Selected',[1]),playlist(7,'Unselected peer',[1])]
                native=SimpleNamespace(catalog=view,files=());previous=baseline([])
                before=deepcopy((view,previous))
                with self.assertRaisesRegex(ValueError,'Ambiguous CDJ playlist identities') as refusal:
                    current_baseline(native,previous,42)
                self.assertTrue(str(refusal.exception).endswith('Device Library Plus' if key=='playlists' else 'Device Library'))
                self.assertEqual((view,previous),before)

    def test_equal_native_ids_across_firmware_keep_their_independent_catalog_rows(self):
        view=dict(track_rows=[song(7,1)],classic_track_rows=[song(7,2,77)],
            playlists=[playlist(7,'Plus',[7])],classic_playlists=[playlist(7,'Classic',[7])])
        native=SimpleNamespace(catalog=view,files=());before=deepcopy(view)
        result=current_baseline(native,None,42)
        self.assertEqual(result['view'],before)
        self.assertEqual(native.catalog,before)

    def reconcile(self, old, new):
        previous=baseline(old)
        native=SimpleNamespace(catalog=dict(playlists=new,track_rows=[]),files=())
        before=deepcopy((previous,native.catalog))
        result=current_baseline(native,previous,42)
        self.assertEqual((previous,native.catalog),before)
        return {p['id']:p.get('source_id') for p in result['view']['playlists']}

    def test_binding_matches_full_folder_path_and_kind_when_native_ids_change(self):
        old=[playlist(1,'A',folder=True),playlist(2,'Set',parent=1,source=101),
             playlist(3,'B',folder=True),playlist(4,'Set',parent=3,source=102)]
        new=[playlist(11,'A',folder=True),playlist(12,'Set',parent=11),
             playlist(13,'B',folder=True),playlist(14,'Set',parent=13),
             playlist(15,'Set',parent=11,folder=True)]
        self.assertEqual(self.reconcile(old,new),{'11':None,'12':101,'13':None,'14':102,'15':None})

    def test_duplicate_paths_remain_unbound_and_exact_identity_fallback_survives_rename(self):
        old=[playlist(1,'Duplicate',[1],source=101),playlist(2,'Old name',[2,1,2],source=102)]
        new=[playlist(3,'Duplicate',[1]),playlist(4,'Duplicate',[1]),
             playlist(2,'New name',[2,1,2])]
        self.assertEqual(self.reconcile(old,new),{'3':None,'4':None,'2':102})

    def test_fallback_rejects_changed_members_and_empty_unmatched_playlist(self):
        old=[playlist(1,'Before',[1,2],source=101),playlist(2,'Empty',source=102)]
        new=[playlist(1,'After',[2,1]),playlist(2,'Also renamed')]
        self.assertEqual(self.reconcile(old,new),{'1':None,'2':None})

    def test_reconciliation_returns_detached_view_and_manifest_owners_without_changing_inputs(self):
        previous=baseline([playlist(7,'Set',[1,1],source=100)],[song(1,1)])
        previous.update(files={'Contents/1.wav':dict(size=1,sha256='a'*64,owned=True)},
            track_inputs={'1':dict(saved=['identity'])},playlist_hints={'7':dict(names=['Set'])},
            opaque=dict(values=['preserved']))
        previous['opaque_peer']=previous['opaque'];previous['old_view_alias']=previous['view']
        catalog=dict(playlists=[playlist(7,'Set',[1,1])],track_rows=[song(1,1)],
                     classic_track_rows=[song(1,1)],preferences=dict(colors=['white']))
        native=SimpleNamespace(catalog=catalog,files=())
        before=deepcopy((previous,catalog));result=current_baseline(native,previous,42)
        self.assertEqual((previous,catalog),before)
        self.assertEqual(result['view']['playlists'][0]['source_id'],100)
        self.assertNotIn('source_id',catalog['playlists'][0])
        self.assertIs(result['opaque'],result['opaque_peer'])
        self.assertIsNot(result['opaque'],previous['opaque'])
        self.assertIsNot(result['old_view_alias'],previous['view'])
        self.assertEqual(result['old_view_alias'],previous['view'])
        result['files']['Contents/1.wav']['owned']=False
        result['track_inputs']['1']['saved'].append('later')
        result['playlist_hints']['7']['names'].append('later')
        result['opaque']['values'].append('later')
        result['old_view_alias']['playlists'][0]['entries'].append(('later','/Contents/later.wav'))
        result['view']['playlists'][0]['entries'].clear()
        result['view']['track_rows'][0]['audio']='/Contents/later.wav'
        result['view']['preferences']['colors'].append('later')
        self.assertEqual((previous,catalog),before)

    def test_foreign_master_resets_only_its_bindings_and_keeps_detached_unknown_history(self):
        previous=baseline([playlist(7,'Set',[1],source=100)],[song(1,1)])
        previous.update(selection=[100],track_inputs={'1':dict(saved=['old'])},
            playlist_hints={'7':['old']},extra=dict(history=[dict(value='kept')]))
        catalog=dict(playlists=[playlist(7,'Set',[1])],track_rows=[song(1,1,77)])
        before=deepcopy((previous,catalog))
        result=current_baseline(SimpleNamespace(catalog=catalog,files=()),previous,77)
        self.assertEqual(result['selection'],[]);self.assertEqual(result['track_inputs'],{})
        self.assertEqual(result['playlist_hints'],{});self.assertEqual(result['foreign_tracks'],[1])
        self.assertEqual(result['foreign_playlists'],[7])
        self.assertEqual(result['extra'],previous['extra']);self.assertIsNot(result['extra'],previous['extra'])
        result['extra']['history'][0]['value']='later'
        self.assertEqual((previous,catalog),before)


class CdjPlacementOwnership(unittest.TestCase):
    def test_analysis_variants_preserve_physical_parent_dot_unicode_and_backslash_spelling(self):
        for analysis, prefix in (
                ('/PIONEER//USBANLZ/../ABC/./ANLZ0000.EXT', 'PIONEER/USBANLZ/../ABC/ANLZ0000.'),
                ('/folder/.hidden', 'folder/.hidden.'),
                ('/folder/file..', 'folder/file..'),
                ('/folder/a.b.c', 'folder/a.b.'),
                ('/Café/Case\\Name.dat', 'Café/Case\\Name.')):
            with self.subTest(analysis=analysis):
                row = song(1, 1)
                row.update(audio='/Contents//./a.wav', analysis=analysis)
                before = deepcopy(row)
                self.assertEqual(referenced_files({'track_rows': [row]}),
                    {'Contents/a.wav', prefix + 'DAT', prefix + 'EXT', prefix + '2EX'})
                self.assertEqual(row, before)

    def test_analysis_variants_keep_empty_basename_refusal(self):
        for analysis in ('/', '.', './'):
            with self.subTest(analysis=analysis):
                row = song(1, 1)
                row['analysis'] = analysis
                with self.assertRaises(ValueError):
                    referenced_files({'track_rows': [row]})

    def test_retirement_protects_case_and_unicode_aliases_without_folding_physical_paths(self):
        row=song(1,1);row.update(audio='/Contents/Café/Track.WAV',
            analysis='/PIONEER/USBANLZ/ABC/ANLZ0000.DAT')
        view={'track_rows':[row]}
        needed={unicodedata.normalize('NFD','Contents/CAFÉ/track.wav'),
                'pioneer/usbanlz/abc/anlz0000.dat','pioneer/usbanlz/abc/anlz0000.ext'}
        before=deepcopy((view,needed))
        self.assertEqual(unreferenced_files(view,needed),{'PIONEER/USBANLZ/ABC/ANLZ0000.2EX'})
        self.assertEqual((view,needed),before)
        needed.add('pioneer/usbanlz/abc/anlz0000.2ex')
        self.assertEqual(unreferenced_files(view,needed),set())

    def test_same_leaf_in_another_directory_does_not_protect_unused_audio(self):
        row=song(1,1);row['audio']='/Contents/Selected/Track.WAV'
        self.assertEqual(unreferenced_files({'track_rows':[row]},{'Contents/Other/track.wav'}),
                         {'Contents/Selected/Track.WAV'})

    def inputs(self,*,conflict='both',same_id=False,reverse=False,owned=True,same_owner=False,spelling=False,relative=False):
        dto=dict(id=1,artist='Ärtist',album='Album',source_path='/generated/1.wav')
        fresh_catalog=dict(db_id=42,by_source={1:1})
        empty=baseline([]);audio,analysis=_placements([dto],fresh_catalog,empty)[1]
        selected=song(1,1);selected.update(audio=audio,analysis=analysis+'/ANLZ0000.DAT')
        peer=song(1 if same_id else 2,1 if same_owner else 2,42 if same_owner else 77)
        peer.update(audio=audio if conflict in ('both','audio') else '/Contents/Foreign/peer.wav',
                    analysis=selected['analysis'] if conflict in ('both','analysis') else '/PIONEER/USBANLZ/foreign/ANLZ0000.DAT')
        if spelling:peer['audio']=unicodedata.normalize('NFD',peer['audio']).swapcase()
        if relative:
            peer['audio']=peer['audio'].lstrip('/');peer['analysis']=peer['analysis'].lstrip('/')
        job=Playlist('Set',[],keys=['1'],pid='selected')
        old_playlist=playlist(7,'Set',source=_stable_id('playlist:selected'))
        old_playlist['entries']=[('Source song',audio)]
        saved=baseline([old_playlist],[deepcopy(selected)])
        for row in (selected,peer):
            saved['files'][row['audio'].lstrip('/')]=dict(owned=owned,size=1,sha256='a'*64)
            path=PurePosixPath(row['analysis'].lstrip('/'))
            for ext in ('DAT','EXT','2EX'):
                saved['files'][str(path.with_suffix('.'+ext))]=dict(owned=owned,size=1,sha256='a'*64)
        native=SimpleNamespace(catalog=dict(playlists=[{key:value for key,value in old_playlist.items() if key!='source_id'}],
            track_rows=[selected],classic_track_rows=[peer],classic_playlists=[]),files=())
        previous=current_baseline(native,saved,42)
        self.assertEqual(previous['files'][audio.lstrip('/')]['owned'],owned)
        lib=Library({'1':Track('1','Source song','Ärtist','file:///generated/1.wav')},[job],
                    'generated.db',source_library_id='42')
        catalog=_catalog(lib,[job],previous,(),True)
        if reverse:
            previous['view']['track_rows'],previous['view']['classic_track_rows']=(
                previous['view']['classic_track_rows'],previous['view']['track_rows'])
        return dto,catalog,previous,(audio,analysis)

    def test_fresh_selected_id_cannot_reuse_a_path_owned_by_another_classic_identity(self):
        dto,catalog,previous,original=self.inputs(same_id=True)
        self.assertNotEqual(catalog['by_source'][1],1)
        before=deepcopy((dto,catalog,previous))
        placed=_placements([dto],catalog,previous)[1]
        self.assertNotEqual(placed[0],original[0]);self.assertNotEqual(placed[1],original[1])
        self.assertEqual((dto,catalog,previous),before)

    def test_audio_and_analysis_owner_conflicts_are_order_independent_for_fresh_and_known_paths(self):
        for conflict in ('audio','analysis','both'):
            for reverse in (False,True):
                for known in (False,True):
                    with self.subTest(conflict=conflict,reverse=reverse,known=known):
                        dto,catalog,previous,original=self.inputs(conflict=conflict,reverse=reverse)
                        reuse={1:original} if known else {}
                        before=deepcopy((dto,catalog,previous))
                        placed=_placements([dto],catalog,previous,reuse)[1]
                        self.assertNotEqual(placed[0],original[0]);self.assertNotEqual(placed[1],original[1])
                        self.assertEqual(reuse,{})
                        self.assertEqual((dto,catalog,previous),before)

    def test_conflict_remains_reserved_after_the_matching_owner_appears_again(self):
        dto,catalog,previous,original=self.inputs()
        # The complete inventory is ownerA→ownerB→ownerA for these paths.
        a=deepcopy(previous['view']['track_rows'][0]);b=previous['view']['classic_track_rows'][0]
        previous['view']['classic_track_rows']=[a,b]
        reuse={1:original};placed=_placements([dto],catalog,previous,reuse)[1]
        self.assertNotEqual(placed[0],original[0]);self.assertNotEqual(placed[1],original[1])
        self.assertEqual(reuse,{})

    def test_normalized_spelling_does_not_hide_a_conflicting_owner(self):
        dto,catalog,previous,original=self.inputs(conflict='audio',spelling=True)
        placed=_placements([dto],catalog,previous)[1]
        self.assertNotEqual(placed[0],original[0])

    def test_identical_owner_duplicates_keep_owned_fresh_and_known_native_reuse(self):
        for known in (False,True):
            with self.subTest(known=known):
                dto,catalog,previous,original=self.inputs(same_owner=True)
                reuse={1:original} if known else {}
                self.assertEqual(_placements([dto],catalog,previous,reuse)[1],original)
                self.assertEqual(reuse,{1:original} if known else {})

    def test_unique_unowned_native_paths_keep_known_reuse_but_refuse_fresh_overwrite(self):
        dto,catalog,previous,original=self.inputs(same_owner=True,owned=False)
        reuse={1:original}
        self.assertEqual(_placements([dto],catalog,previous,reuse)[1],original)
        self.assertEqual(reuse,{1:original})
        placed=_placements([dto],catalog,previous)[1]
        self.assertNotEqual(placed[0],original[0]);self.assertNotEqual(placed[1],original[1])

    def test_owned_audio_does_not_grant_fresh_overwrite_of_unowned_analysis(self):
        dto,catalog,previous,original=self.inputs(same_owner=True)
        for path,contract in previous['files'].items():
            if path.startswith('PIONEER/USBANLZ/'):contract['owned']=False
        placed=_placements([dto],catalog,previous)[1]
        self.assertNotEqual(placed[0],original[0]);self.assertNotEqual(placed[1],original[1])

    def test_relative_native_references_reserve_the_same_owned_paths_as_rooted_peers(self):
        for conflict in ('audio','analysis','both'):
            for known in (False,True):
                with self.subTest(conflict=conflict,known=known):
                    dto,catalog,previous,original=self.inputs(conflict=conflict,relative=True)
                    reuse={1:original} if known else {}
                    placed=_placements([dto],catalog,previous,reuse)[1]
                    self.assertNotEqual(placed[0],original[0]);self.assertNotEqual(placed[1],original[1])
                    self.assertEqual(reuse,{})

    def test_relative_matching_owner_keeps_owned_and_unowned_known_native_reuse(self):
        for owned in (False,True):
            with self.subTest(owned=owned):
                dto,catalog,previous,original=self.inputs(same_owner=True,owned=owned,relative=True)
                reuse={1:original}
                self.assertEqual(_placements([dto],catalog,previous,reuse)[1],original)
                self.assertEqual(reuse,{1:original})

    def test_lexical_audio_aliases_cannot_hide_a_conflicting_owner(self):
        for alias in ('repeated','dot'):
            for known in (False,True):
                with self.subTest(alias=alias,known=known):
                    dto,catalog,previous,original=self.inputs(conflict='audio')
                    peer=previous['view']['classic_track_rows'][0]
                    peer['audio']=peer['audio'].lstrip('/').replace('/','//' if alias=='repeated' else '/./',1)
                    reuse={1:original} if known else {}
                    placed=_placements([dto],catalog,previous,reuse)[1]
                    self.assertNotEqual(placed[0],original[0]);self.assertNotEqual(placed[1],original[1])
                    self.assertEqual(reuse,{})

    def test_lexical_matching_owner_keeps_known_native_reuse(self):
        for owned in (False,True):
            for known in (False,True):
                with self.subTest(owned=owned,known=known):
                    dto,catalog,previous,original=self.inputs(same_owner=True,owned=owned)
                    previous['view']['classic_track_rows'][0]['audio']=original[0].lstrip('/').replace('/','//./',1)
                    reuse={1:original} if known else {}
                    placed=_placements([dto],catalog,previous,reuse)[1]
                    if known or owned:self.assertEqual(placed,original)
                    else:self.assertNotEqual(placed[0],original[0])
                    self.assertEqual(reuse,{1:original} if known else {})

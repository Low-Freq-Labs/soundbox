"""Compiled renderer + independent decoders, using required offline copies only."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import uuid
import io
from types import SimpleNamespace

from scripts.check_fixtures import cdj_reference
from soundbox import cdj_export, cdj_transaction
from soundbox.cdj_usb import DATABASE_FILES, PROFILE_FILES, read_library, run_renderer
from soundbox.library import Library, Playlist, Track
from soundbox.rekordbox_analysis import read_cues
from research.cdj_export.export_compare import sql_rows

ROOT = Path(__file__).resolve().parents[1]
KEY_SOURCE = ROOT/'native/cdj/vendor/rbxport/crates/rbl-onelibrary/src/key.rs'


class CdjIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = cdj_reference()

    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        self.target = self.root/'USB'
        self.target.mkdir()
        self.volume = str(uuid.uuid4())
        self.token = self.target.stat().st_dev
        self.request = json.loads((self.fixture/'request.json').read_text())
        row = self.request['tracks'][0]
        row['source_path'] = str(self.fixture/row['source_path'])
        row['analysis_source'] = str(self.fixture/row['analysis_source'])
        track = Track('17','Fixture Track','Fixture Artist',(self.fixture/'source.wav').as_uri(),
                      source_uuid='explicit-fixture-uuid',source_analysis_path=row['analysis_source'])
        self.playlist = Playlist('Ordered Fixture',['Folder'],keys=['17','17'],pid='fixture')
        self.lib = Library({'17':track},[self.playlist],'synthetic-master.db',
                           source_kind='rekordbox-db',source_library_id='42')
        self.recovery = self.root/'recovery'
        self.plans = []
        self.addCleanup(lambda:[p.close() for p in self.plans])

    def plan(self, *, global_profile=None):
        # This explicit DTO replaces the source-read boundary only. The real
        # acquisition, Rust renderer, independent readers and transaction run.
        with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=lambda *_a,**_k:deepcopy(self.request)):
            plan = cdj_export.plan_export(self.lib,[self.playlist],self.target,token=self.token,
                     volume_uuid=self.volume,recovery_root=self.recovery,global_profile=global_profile)
        self.plans.append(plan)
        return plan

    def standalone(self):
        with mock.patch('soundbox.cdj_source.capture_metadata', side_effect=lambda *_a,**_k:deepcopy(self.request)):
            plan = cdj_export.plan_export(self.lib, [], self.target, token=self.token,
                volume_uuid=self.volume, recovery_root=self.recovery, additive=True,
                standalone=(self.lib.tracks_by_id['17'],))
        self.plans.append(plan)
        return plan

    def selected(self, playlists, *, standalone=(), art_cache=None,capture_calls=None):
        def capture(_library, tracks, **_kwargs):
            value=deepcopy(self.request);ids={int(t.track_id) for t in tracks}
            if capture_calls is not None:capture_calls.append(tuple(t.track_id for t in tracks))
            value['tracks']=[t for t in value['tracks'] if int(t['id']) in ids]
            value['track_extras']=[t for t in value['track_extras'] if int(t['source_id']) in ids]
            return value
        with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=capture):
            plan=cdj_export.plan_export(self.lib,playlists,self.target,token=self.token,
                volume_uuid=self.volume,recovery_root=self.recovery,additive=True,
                standalone=standalone,art_cache=art_cache)
        self.plans.append(plan)
        return plan

    def extra_track(self, tid):
        source=self.root/'sources'/f'{tid}.wav';source.parent.mkdir(exist_ok=True)
        shutil.copyfile(self.fixture/'source.wav',source)
        dto=deepcopy(self.request['tracks'][0]);dto.update(id=int(tid),source_path=str(source),title=f'Track {tid}')
        extra=deepcopy(self.request['track_extras'][0]);extra['source_id']=int(tid)
        self.request['tracks'].append(dto);self.request['track_extras'].append(extra)
        track=Track(tid,dto['title'],'Fixture Artist',source.as_uri(),source_uuid=f'fixture-{tid}',source_analysis_path=dto['analysis_source'])
        self.lib.tracks_by_id[tid]=track
        return track

    def test_selected_folder_roots_survive_native_render_merge_and_reexport(self):
        self.playlist.folder_path=['SETS','HAMDI']
        old_layout=self.selected([self.playlist]);cdj_transaction.commit(old_layout)
        selected=replace(self.playlist,export_folder_path=['HAMDI'])
        first=self.selected([selected]);cdj_transaction.commit(first)
        other=Playlist('Second set',['SETS','DUB'],list(self.playlist.keys),'2000',
                       export_folder_path=['DUB'])
        self.lib.playlists.append(replace(other,export_folder_path=None))
        second=self.selected([other]);cdj_transaction.commit(second)
        third=self.selected([self.playlist]);cdj_transaction.commit(third)
        native=read_library(self.target,self.token)
        by_id={str(row.id):row for row in native.playlists}
        def display(row):
            parts=[row.title];parent=str(row.parent)
            while parent not in ('','0','root'):
                folder=by_id[parent];parts.insert(0,folder.title);parent=str(folder.parent)
            return ' / '.join(parts)
        names=[display(row) for row in native.playlists if not row.folder]
        self.assertIn('HAMDI / '+self.playlist.name,names)
        self.assertIn('DUB / Second set',names)
        self.assertFalse(any('SETS' in name.split(' / ') for name in names))
        self.assertNotIn('SETS',[row.title for row in native.playlists if row.folder])
        classic=native.catalog['classic_playlists']
        self.assertTrue(classic)
        self.assertNotIn('SETS',[row['title'] for row in classic if row['folder']])
        self.assertEqual(sorted((row['title'],row['parent'],row['folder']) for row in classic),
                         sorted((row.title,str(row.parent),row.folder) for row in native.playlists))
        self.assertEqual(self.playlist.folder_path,['SETS','HAMDI'])
        self.assertIsNone(self.playlist.export_folder_path)

    def plus_connection(self):
        import base64,re,zlib
        from sqlcipher3 import dbapi2 as sqlcipher
        source=KEY_SOURCE.read_text()
        blob=re.search(r'const BLOB: &str = "([^"]+)";',source).group(1)
        xor=re.search(r'const XOR_KEY: &\[u8\] = b"([^"]+)";',source).group(1).encode()
        decoded=base64.b85decode(blob)
        key=zlib.decompress(bytes(byte^xor[i%len(xor)] for i,byte in enumerate(decoded))).decode()
        db=sqlcipher.connect(self.target/DATABASE_FILES[2])
        db.execute("PRAGMA key='"+key.replace("'","''")+"'")
        return db

    def test_projected_root_preserves_real_classic_only_child_and_foreign_named_folder(self):
        self.playlist.folder_path=['SETS','HAMDI']
        other=Playlist('Classic only',['SETS','HAMDI'],[],'other')
        self.lib.playlists.append(other)
        cdj_transaction.commit(self.selected([self.playlist,other]))
        before=read_library(self.target,self.token)
        retained=next(row for row in before.catalog['classic_playlists'] if row['title']=='Classic only')
        with self.plus_connection() as db:
            db.execute('DELETE FROM playlist WHERE playlist_id=?',[int(retained['id'])])
            db.execute('INSERT INTO playlist(playlist_id,sequenceNo,name,image_id,attribute,playlist_id_parent) VALUES(9000,99,?,0,1,0)',
                       ['SETS'])
        changed=read_library(self.target,self.token)
        self.assertNotIn('Classic only',[row.title for row in changed.playlists])
        projected=replace(self.playlist,export_folder_path=['HAMDI'])
        cdj_transaction.commit(self.selected([projected]))
        after=read_library(self.target,self.token)
        peer=next(row for row in after.catalog['classic_playlists'] if row['id']==retained['id'])
        self.assertEqual({key:peer[key] for key in ('title','parent','folder','entries')},
                         {key:retained[key] for key in ('title','parent','folder','entries')})
        self.assertIn(str(retained['parent']),{row['id'] for row in after.catalog['classic_playlists']})
        foreign=next(row for row in after.playlists if row.id=='9000')
        self.assertEqual((foreign.title,str(foreign.parent),foreign.folder),('SETS','0',True))

    def test_browser_membership_ids_preserve_native_records_sharing_one_audio_path(self):
        self.extra_track('18');self.playlist.keys=['17','18','17']
        cdj_transaction.commit(self.plan())
        before=read_library(self.target,self.token)
        tracks={song.source_id:song for song in before.songs}
        with self.plus_connection() as db:
            db.execute('UPDATE content SET path=? WHERE content_id=?',(tracks['17'].path,int(tracks['18'].id)))
        plus=read_library(self.target,self.token,snapshot_only=True)
        playlist=next(p for p in plus.playlists if p.title==self.playlist.name)
        self.assertEqual(playlist.song_ids,(tracks['17'].id,tracks['18'].id,tracks['17'].id))
        self.assertEqual({path for _title,path in playlist.entries},{tracks['17'].path})
        self.assertNotIn('playlist_track_ids',plus.catalog)
        # The independent classic reader retains native membership order too.
        (self.target/DATABASE_FILES[2]).unlink()
        classic=read_library(self.target,self.token,snapshot_only=True)
        self.assertEqual(next(p for p in classic.playlists if p.title==self.playlist.name).song_ids,
                         playlist.song_ids)

    def test_exporting_one_playlist_does_not_capture_or_refresh_other_exported_playlists(self):
        retained_track = self.extra_track('18')
        self.playlist.keys = ['18']
        cdj_transaction.commit(self.selected([self.playlist]))
        second = Playlist('Selected only', [], keys=['17'], pid='selected-only')
        self.lib.playlists.append(second)
        cdj_transaction.commit(self.selected([second]))
        before = read_library(self.target, self.token)
        retained_playlist = next(p for p in before.playlists if p.title == self.playlist.name)
        retained_song = next(s for s in before.songs if s.source_id == '18')
        # The earlier source playlist has changed and its source is unavailable.
        # Exporting a different selected playlist must still be independent.
        self.playlist.name = 'Changed on desktop'
        self.playlist.keys = []
        retained_track.path.unlink()
        forbidden = {retained_track.path, self.target / retained_song.path.lstrip('/')}
        original = Path.open
        def guarded(path, *args, **kwargs):
            if path in forbidden:
                raise AssertionError('Unselected source or retained USB audio opened')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'open', guarded):
            plan = self.selected([second])
            self.assertFalse(plan.requires_commit)
            cdj_transaction.commit(plan)
        after = read_library(self.target, self.token)
        self.assertEqual(next(p for p in after.playlists if p.id == retained_playlist.id), retained_playlist)
        self.assertEqual(next(s for s in after.songs if s.source_id == '18'), retained_song)

    def test_freshly_formatted_initialization_publishes_only_native_assets(self):
        from soundbox import my_settings
        profile = {'MYSETTING.DAT': {'tempo_range': 'ten'}}
        with mock.patch('soundbox.cdj_source.capture_metadata', side_effect=AssertionError('Initialization read source')):
            plan = cdj_export.plan_initialize(self.target, token=self.token, volume_uuid=self.volume,
                name='TEST USB', profile=profile, recovery_root=self.recovery)
        self.plans.append(plan)
        self.assertEqual(set(plan.manifest['files']), set(DATABASE_FILES) | {'PIONEER/DEVSETTING.DAT'}
                         | {'PIONEER/' + name for name in my_settings.new_files(profile)})
        self.assertFalse((plan.candidate / '.rbxport-write.lock').exists())
        cdj_transaction.commit(plan)
        result = read_library(self.target, self.token)
        self.assertEqual(result.name, 'TEST USB')
        self.assertEqual(result.songs, ())
        self.assertEqual(result.playlists, ())
        self.assertFalse((self.target / '.rbxport-write.lock').exists())
        for name, raw in my_settings.new_files(profile).items():
            self.assertEqual((self.target / 'PIONEER' / name).read_bytes(), raw)

    def test_cleanup_preserves_different_collection_only_record_with_same_numeric_id(self):
        cdj_transaction.commit(self.selected([self.playlist]))
        before=read_library(self.target,self.token)
        original=before.songs[0]
        foreign=self.target/'Contents/Foreign/other.wav';foreign.parent.mkdir()
        shutil.copyfile(self.fixture/'source.wav',foreign)
        db=self.plus_connection()
        try:
            db.execute("UPDATE content SET masterDbId=77,masterContentId=81,title='Unrelated collection song',path='/Contents/Foreign/other.wav',analysisDataFilePath='' WHERE content_id=?",[int(original.id)])
            db.execute('DELETE FROM playlist_content WHERE content_id=?',[int(original.id)])
            db.commit()
        finally:db.close()
        self.playlist.keys=[]
        plan=self.selected([self.playlist])
        view=plan.manifest['view']
        self.assertEqual(view['classic_track_rows'],[])
        self.assertEqual([r['title'] for r in view['track_rows']],['Unrelated collection song'])
        cdj_transaction.commit(plan)
        self.assertFalse((self.target/original.path.lstrip('/')).exists())
        self.assertTrue(foreign.is_file())

    def test_selected_export_removes_only_last_playlist_references_and_reclaims_payloads(self):
        from PIL import Image
        image=io.BytesIO();Image.new('RGB',(20,20),'red').save(image,format='JPEG')
        art=SimpleNamespace(export_image_snapshot=lambda _tid:image.getvalue())
        cdj_transaction.commit(self.selected([self.playlist],art_cache=art))
        self.extra_track('18');orphan=self.extra_track('19')
        shared=Playlist('Shared',[],keys=['17','18'],pid='shared');self.lib.playlists.append(shared)
        cdj_transaction.commit(self.selected([shared],standalone=(orphan,),art_cache=art))
        before=read_library(self.target,self.token)
        removed=next(s for s in before.songs if s.source_id=='17')
        self.playlist.keys=[]
        kept=self.selected([self.playlist],art_cache=art)
        self.assertFalse(any(c.new_sha256 is None for c in kept.changes))
        cdj_transaction.commit(kept)
        self.assertTrue((self.target/removed.path.lstrip('/')).is_file())
        shared.keys=['18']
        prune=self.selected([shared],art_cache=art)
        deletions=[c for c in prune.changes if c.retire]
        self.assertIn(removed.path.lstrip('/'),[c.path for c in deletions])
        self.assertFalse(any(c.path.startswith('PIONEER/Artwork/') for c in deletions))
        cdj_transaction.commit(prune)
        self.assertFalse((self.target/removed.path.lstrip('/')).exists())
        self.assertEqual({s.source_id for s in read_library(self.target,self.token).songs},{'18','19'})
        backup=self.target/'.soundbox-cdj/transactions'/prune.manifest['generation']
        self.assertTrue(all(not (backup/c.path).exists() for c in deletions))
        self.assertFalse((backup/DATABASE_FILES[0]).exists())
        self.assertFalse((self.target/cdj_transaction.JOURNAL).exists())

    def test_removed_member_rollback_and_committed_retirement_resume(self):
        cdj_transaction.commit(self.selected([self.playlist]))
        before={p:p.read_bytes() for p in self.target.rglob('*') if p.is_file()}
        self.playlist.keys=[]
        prune=self.selected([self.playlist])
        class Crash(BaseException):pass
        def crash_on_removal(_done,_total,path):
            if path.startswith('Contents/'):raise Crash()
        with self.assertRaises(Crash):cdj_transaction.commit(prune,on_progress=crash_on_removal)
        session=cdj_transaction.CdjSession(self.target,[],token=self.token,volume_uuid=self.volume)
        cdj_transaction.recover(session,self.recovery)
        for path,raw in before.items():self.assertEqual(path.read_bytes(),raw)
        again=self.selected([self.playlist])
        with mock.patch('soundbox.cdj_transaction._retire_removed',side_effect=Crash),self.assertRaises(Crash):
            cdj_transaction.commit(again)
        deletions=[c for c in again.changes if c.retire]
        self.assertTrue(deletions)
        backup=self.target/'.soundbox-cdj/transactions'/again.manifest['generation']
        # Simulate interruption after retiring one exact original, then resume.
        (backup/deletions[0].path).unlink()
        cdj_transaction.recover(session,self.recovery)
        self.assertTrue(all(not (backup/c.path).exists() and not (self.target/c.path).exists() for c in deletions))
        self.assertEqual(read_library(self.target,self.token).songs,())

    def test_unrelated_plus_only_song_and_playlist_difference_do_not_block_selected_export(self):
        import base64,re,zlib
        from sqlcipher3 import dbapi2 as sqlcipher
        cdj_transaction.commit(self.selected([self.playlist]))
        source=KEY_SOURCE.read_text()
        blob=re.search(r'const BLOB: &str = "([^"]+)";',source).group(1)
        xor=re.search(r'const XOR_KEY: &\[u8\] = b"([^"]+)";',source).group(1).encode()
        decoded=base64.b85decode(blob)
        key=zlib.decompress(bytes(byte^xor[i%len(xor)] for i,byte in enumerate(decoded))).decode()
        db=sqlcipher.connect(self.target/DATABASE_FILES[2])
        try:
            db.execute("PRAGMA key='"+key.replace("'","''")+"'")
            columns=[r[1] for r in db.execute('PRAGMA table_info(content)')]
            replacements={'content_id':'5000','masterContentId':'9999','masterDbId':'71', 'title':"'Unrelated native song'"}
            db.execute('INSERT INTO content SELECT '+','.join(replacements.get(c,'"'+c+'"') for c in columns)+' FROM content LIMIT 1')
            db.execute("UPDATE playlist SET name='Different Plus title' WHERE attribute=0")
            db.commit()
        finally:db.close()
        second=Playlist('Second',[],keys=['17'],pid='second');self.lib.playlists.append(second)
        original=Path.open
        def guarded(path,*args,**kwargs):
            if path.is_relative_to(self.target/'Contents') or path.is_relative_to(self.target/'PIONEER/USBANLZ'):
                raise AssertionError('Unrelated/retained media was opened')
            return original(path,*args,**kwargs)
        with mock.patch.object(Path,'open',guarded):plan=self.selected([second])
        view=plan.manifest['view']
        self.assertIn(5000,[t['id'] for t in view['track_rows']])
        self.assertNotIn(5000,[t['id'] for t in view['classic_track_rows']])
        self.assertIn('Different Plus title',[p['title'] for p in view['playlists']])
        self.assertIn('Ordered Fixture',[p['title'] for p in view['classic_playlists']])
        with mock.patch.object(Path,'open',guarded):cdj_transaction.commit(plan)

    def _check_cross_catalog_path_owner_preservation(self,*,distinct_classic_id,relative_classic_paths=False,
                                                   repeated_classic_separator=False,repeat=False,delete=False,
                                                   classic_audio_alias=None):
        import struct,wave
        from research.cdj_export.export_compare import pdb_rows
        from soundbox.cdj_incremental import referenced_files
        if classic_audio_alias=='nfd':self.request['tracks'][0]['artist']='Café Fixture'
        keep=Playlist('Unselected peer',[],keys=['17'],pid='keep-peer');self.lib.playlists.append(keep)
        cdj_transaction.commit(self.selected([self.playlist,keep]))
        initial=read_library(self.target,self.token);original=initial.songs[0]
        classic_path=self.target/DATABASE_FILES[0];raw=classic_path.read_bytes();edited=bytearray(raw)
        if delete:
            # Retain the already generated Classic Keep while normal Delete
            # removes its Plus peer. This leaves an outside Classic-only owner.
            keep_id=next(p.id for p in initial.playlists if p.title==keep.name)
            drop=cdj_export.plan_playlist_delete(self.target,[keep_id],token=self.token,
                volume_uuid=self.volume,recovery_root=self.recovery,expected_catalog_files=dict(initial.files))
            self.plans.append(drop);cdj_transaction.commit(drop)
        row=pdb_rows(raw)[0][0];self.assertEqual(raw.count(row),1);offset=raw.index(row)
        struct.pack_into('<2I',edited,offset+20,901,77)
        foreign_id=5000 if distinct_classic_id else int(original.id)
        if distinct_classic_id:
            struct.pack_into('<I',edited,offset+72,foreign_id)
            for entry in pdb_rows(raw)[8]:
                if struct.unpack_from('<I',entry,4)[0]!=int(original.id):continue
                self.assertEqual(raw.count(entry),1)
                struct.pack_into('<I',edited,raw.index(entry)+4,foreign_id)
        if relative_classic_paths:
            from research.cdj_export.rows import read_string,write_string
            from soundbox.cdj_pdb import audit
            for slot in (14,20):
                pointer=struct.unpack_from('<H',row,94+2*slot)[0]
                text,encoding,length=read_string(row,pointer)
                self.assertTrue(text.startswith('/'))
                shorter=write_string(text[1:],encoding);self.assertLessEqual(len(shorter),length)
                edited[offset+pointer:offset+pointer+length]=shorter+b'\0'*(length-len(shorter))
                self.assertEqual(read_string(edited,offset+pointer)[0],text[1:])
            self.assertEqual(len(edited),len(raw));self.assertEqual(audit(edited)['issues'],[])
        if repeated_classic_separator:
            from research.cdj_export.rows import read_string,write_string
            from soundbox.cdj_pdb import audit
            pointer=struct.unpack_from('<H',row,94+2*20)[0]
            text,encoding,length=read_string(row,pointer)
            self.assertTrue(text.startswith('/Contents/'))
            alias=text[1:].replace('/','//',1)
            encoded=write_string(alias,encoding);self.assertEqual(len(encoded),length)
            edited[offset+pointer:offset+pointer+length]=encoded
            self.assertEqual(read_string(edited,offset+pointer)[0],alias)
            if not delete:
                # Give this foreign audio owner its own analysis directory so
                # an independent analysis collision cannot mask the audio gap.
                pointer=struct.unpack_from('<H',row,94+2*14)[0]
                text,encoding,length=read_string(row,pointer)
                peer_analysis='/PIONEER/USBANLZ/PEER/ANLZ0000.DAT'
                encoded=write_string(peer_analysis,encoding);self.assertLessEqual(len(encoded),length)
                edited[offset+pointer:offset+pointer+length]=encoded+b'\0'*(length-len(encoded))
                for extension in ('DAT','EXT','2EX'):
                    destination=(self.target/peer_analysis.lstrip('/')).with_suffix('.'+extension)
                    destination.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile((self.target/text.lstrip('/')).with_suffix('.'+extension),destination)
            self.assertEqual(len(edited),len(raw));self.assertEqual(audit(edited)['issues'],[])
        if classic_audio_alias:
            import unicodedata
            from research.cdj_export.rows import read_string,write_string
            from soundbox.cdj_pdb import audit
            pointer=struct.unpack_from('<H',row,94+2*20)[0]
            text,encoding,length=read_string(row,pointer)
            alias=(unicodedata.normalize('NFD',text.lstrip('/')) if classic_audio_alias=='nfd'
                   else text.replace('Fixture Artist','fixture Artist'))
            self.assertNotEqual(alias,text)
            encoded=write_string(alias,encoding);self.assertLessEqual(len(encoded),length)
            edited[offset+pointer:offset+pointer+length]=encoded+b'\0'*(length-len(encoded))
            self.assertEqual(read_string(edited,offset+pointer)[0],alias)
            self.assertEqual(len(edited),len(raw));self.assertEqual(audit(edited)['issues'],[])
        classic_path.write_bytes(edited)
        before=read_library(self.target,self.token)
        peer=next(row for row in before.catalog['classic_track_rows'] if row['id']==foreign_id)
        self.assertEqual((peer['master_db_id'],peer['source_id']),(77,901))
        if relative_classic_paths or repeated_classic_separator or classic_audio_alias:
            from soundbox.cdj_usb import prepare_playback
            if not classic_audio_alias or classic_audio_alias=='nfd':self.assertFalse(peer['audio'].startswith('/'))
            if relative_classic_paths:self.assertFalse(peer['analysis'].startswith('/'))
            if repeated_classic_separator:self.assertIn('//',peer['audio'])
            selected_peer=replace(original,id=str(peer['id']),source_id=str(peer['source_id']),
                                  path=peer['audio'],analysis=peer['analysis'])
            audio,analysis=prepare_playback(self.target,self.token,selected_peer)
            self.assertTrue(audio.samefile(self.target/original.path.lstrip('/')))
            self.assertTrue(analysis.samefile(self.target/peer['analysis'].lstrip('/')))
        peer_playlist=next(row for row in before.catalog['classic_playlists'] if row['title']=='Unselected peer')
        references=referenced_files({'track_rows':[peer]})
        facts={path:((self.target/path).read_bytes(),(self.target/path).stat().st_ino,
                     (self.target/path).stat().st_mtime_ns) for path in references}
        if delete:
            owned=json.loads((self.target/cdj_transaction.MANIFEST).read_bytes())
            self.assertTrue(owned['files'][original.path.lstrip('/')]['owned'])
            selected_id=next(p.id for p in before.playlists if p.title==self.playlist.name)
            with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=AssertionError('Delete read source')):
                plan=cdj_export.plan_playlist_delete(self.target,[selected_id],token=self.token,
                    volume_uuid=self.volume,recovery_root=self.recovery,expected_catalog_files=dict(before.files))
            self.plans.append(plan);cdj_transaction.commit(plan)
            after=read_library(self.target,self.token)
            for key in ('playlists','classic_playlists'):
                self.assertNotIn(int(selected_id),{int(row['id']) for row in after.catalog[key]})
            for path,(contents,inode,mtime) in facts.items():
                current=self.target/path
                self.assertTrue(current.exists(),'Outside peer asset deleted: '+path)
                self.assertTrue(current.read_bytes()==contents,'Outside peer bytes changed: '+path)
                self.assertEqual((current.stat().st_ino,current.stat().st_mtime_ns),(inode,mtime))
            self.assertFalse(any(change.retire and change.path==original.path.lstrip('/') for change in plan.changes))
            self.assertEqual(next(row for row in after.catalog['classic_track_rows'] if row['id']==foreign_id),peer)
            self.assertEqual(next(row for row in after.catalog['classic_playlists'] if row['id']==peer_playlist['id']),peer_playlist)
            self.assertIn(int(original.id),{int(row['id']) for row in after.catalog['track_rows']})
            return
        # Change only generated source audio, keeping the leaf that collides
        # with the native placement. Required immutable fixture stays exact.
        immutable=self.fixture/'source.wav';immutable_raw=immutable.read_bytes()
        source=self.root/'changed-source'/'source.wav';source.parent.mkdir()
        with wave.open(str(immutable),'rb') as stream:
            params=stream.getparams();frames=bytearray(stream.readframes(stream.getnframes()))
        self.assertTrue(frames);frames[0]^=1
        with wave.open(str(source),'wb') as stream:stream.setparams(params);stream.writeframes(frames)
        wanted=source.read_bytes();self.assertNotEqual(wanted,(self.target/original.path.lstrip('/')).read_bytes())
        self.request['tracks'][0].update(source_path=str(source),file_size=source.stat().st_size)
        self.request['track_extras'][0]['information_update_count']+=1
        self.lib.tracks_by_id['17']=replace(self.lib.tracks_by_id['17'],location_uri=source.as_uri())
        plan=self.selected([self.playlist]);cdj_transaction.commit(plan)
        after=read_library(self.target,self.token)
        for path in sorted(references):
            current=self.target/path;old_bytes,inode,mtime=facts[path]
            # Full byte equality, with a bounded failure message: unittest's
            # multiline diff of native binary packets can dominate a red case.
            self.assertTrue(current.read_bytes()==old_bytes,'Unrelated asset bytes changed: '+path)
            self.assertEqual((current.stat().st_ino,current.stat().st_mtime_ns),(inode,mtime))
        self.assertEqual(next(row for row in after.catalog['classic_track_rows'] if row['id']==foreign_id),peer)
        self.assertEqual(next(row for row in after.catalog['classic_playlists'] if row['id']==peer_playlist['id']),peer_playlist)
        selected=next(row for row in after.playlists if row.title==self.playlist.name)
        fresh=next(song for song in after.songs if song.id==selected.song_ids[0])
        self.assertEqual(fresh.source_id,'17');self.assertNotEqual(fresh.path,original.path)
        self.assertTrue((self.target/fresh.path.lstrip('/')).read_bytes()==wanted,'Selected audio differs from source')
        self.assertTrue(immutable.read_bytes()==immutable_raw,'Required immutable source fixture changed')
        self.assertFalse((self.target/cdj_transaction.JOURNAL).exists())
        if repeat:
            from soundbox import cdj_incremental
            selected_row=next(row for row in after.catalog['track_rows'] if str(row['id'])==fresh.id)
            protected=references|referenced_files({'track_rows':[selected_row]})|{p for p,_ in after.files}|{cdj_transaction.MANIFEST}
            before_repeat={path:((self.target/path).read_bytes(),(self.target/path).stat().st_ino,
                                (self.target/path).stat().st_mtime_ns) for path in protected}
            commands=[];captures=[];renderer=cdj_incremental.run_renderer
            def guarded(command,*args,**kwargs):
                commands.append(command)
                if command in ('render','merge'):raise AssertionError('Unchanged export reconstructed catalogs')
                return renderer(command,*args,**kwargs)
            with mock.patch.object(cdj_incremental,'acquire_source',side_effect=AssertionError('Unchanged source audio acquired')), \
                    mock.patch.object(cdj_incremental,'run_renderer',side_effect=guarded):
                same=self.selected([self.playlist],capture_calls=captures)
                self.assertFalse(same.changes);self.assertFalse(same.requires_commit)
                cdj_transaction.commit(same)
            self.assertEqual(commands,[]);self.assertEqual(captures,[('17',),('17',)])
            again=read_library(self.target,self.token)
            self.assertEqual(next(song for song in again.songs if song.id==fresh.id),fresh)
            self.assertEqual(next(row for row in again.catalog['classic_track_rows'] if row['id']==foreign_id),peer)
            for path,(contents,inode,mtime) in before_repeat.items():
                current=self.target/path
                self.assertTrue(current.read_bytes()==contents,'No-op changed bytes: '+path)
                self.assertEqual((current.stat().st_ino,current.stat().st_mtime_ns),(inode,mtime))

    def test_changed_audio_with_conflicting_classic_identity_keeps_unselected_peer_bytes(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=False)

    def test_known_native_placement_with_another_classic_owner_keeps_unselected_peer_bytes(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=True)

    def test_relative_classic_path_owner_keeps_unselected_peer_bytes_during_changed_export(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=False,relative_classic_paths=True)

    def test_repeat_after_classic_identity_conflict_keeps_new_binding_without_source_acquisition(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=False,repeat=True)

    def test_repeat_after_distinct_classic_owner_keeps_unchanged_native_placement(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=True,repeat=True)

    def test_repeated_separator_classic_owner_keeps_peer_bytes_during_changed_export(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=True,repeated_classic_separator=True)

    def test_add_and_replace_after_deleting_earlier_siblings_preserves_sparse_order(self):
        a, b, c, d = [Playlist(name, [], ['17'], pid=str(51+i)) for i, name in enumerate('ABCD')]
        cdj_transaction.commit(self.selected([c, b, a]))
        initial = read_library(self.target, self.token, check_pair=True)
        delete = cdj_export.plan_playlist_delete(self.target,
            [p.id for p in initial.playlists if p.title in ('C', 'B')],
            token=self.token, volume_uuid=self.volume, recovery_root=self.recovery,
            expected_catalog_files=initial.files)
        self.plans.append(delete)
        cdj_transaction.commit(delete)
        for selected, expected in (([b], ['A', 'B']), ([d], ['A', 'B', 'D']), ([a], ['A', 'B', 'D'])):
            if selected == [a]:
                a.keys.append('17')
            cdj_transaction.commit(self.selected(selected))
            native = read_library(self.target, self.token, check_pair=True)
            self.assertEqual([p.title for p in native.playlists], expected)
        self.assertEqual(len(native.playlists[0].song_ids), 2)

    def test_delete_preserves_classic_only_owner_using_a_repeated_separator(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=True,repeated_classic_separator=True,delete=True)

    def test_delete_preserves_classic_only_owner_using_a_case_alias(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=True,delete=True,classic_audio_alias='case')

    def test_delete_preserves_classic_only_owner_using_an_nfd_alias(self):
        self._check_cross_catalog_path_owner_preservation(distinct_classic_id=True,delete=True,classic_audio_alias='nfd')

    def _ambiguous_classic_tracks(self):
        import struct
        from research.cdj_export.export_compare import pdb_rows
        from soundbox.cdj_pdb import audit
        self.extra_track('18')
        keep=Playlist('Unselected duplicate peer',[],keys=['18'],pid='duplicate-peer')
        self.lib.playlists.insert(0,keep)
        self.request['tracks'].reverse();self.request['track_extras'].reverse()
        cdj_transaction.commit(self.selected([keep,self.playlist]))
        initial=read_library(self.target,self.token)
        selected_id=int(next(song.id for song in initial.songs if song.source_id=='17'))
        peer_id=int(next(song.id for song in initial.songs if song.source_id=='18'))
        path=self.target/DATABASE_FILES[0];raw=path.read_bytes();edited=bytearray(raw)
        rows=pdb_rows(raw)[0]
        self.assertEqual([struct.unpack_from('<I',row,20)[0] for row in rows],[18,17])
        peer=next(row for row in rows if struct.unpack_from('<I',row,20)[0]==18)
        self.assertEqual(raw.count(peer),1)
        struct.pack_into('<I',edited,raw.index(peer)+72,selected_id)
        # Short entry bodies also occur in other tables. Use audited live row
        # slots rather than treating a global byte-pattern match as location.
        report=audit(raw);size=report['page_size'];patched=0
        entries=next(table for table in report['tables'] if table['type']==8)
        for page in entries['pages']:
            if page['flags']&0x40:continue
            start=page['index']*size
            for slot in range(page['slots']):
                group,within=divmod(slot,16);end=start+size-group*36
                if not struct.unpack_from('<H',raw,end-4)[0]&(1<<within):continue
                at=start+40+struct.unpack_from('<H',raw,end-6-within*2)[0]
                if struct.unpack_from('<I',raw,at+4)[0]!=peer_id:continue
                struct.pack_into('<I',edited,at+4,selected_id);patched+=1
        self.assertEqual(patched,sum(struct.unpack_from('<I',entry,4)[0]==peer_id for entry in pdb_rows(raw)[8]))
        self.assertEqual(len(edited),len(raw));self.assertEqual(audit(edited)['issues'],[])
        path.write_bytes(edited);native=read_library(self.target,self.token)
        classic=native.catalog['classic_track_rows']
        self.assertEqual([int(row['id']) for row in classic],[selected_id,selected_id])
        self.assertEqual([row['source_id'] for row in classic],[18,17])
        self.assertEqual(len({int(row['id']) for row in native.catalog['track_rows']}),2)
        return native

    def test_ambiguous_classic_track_ids_refuse_edits_without_losing_a_peer(self):
        self._ambiguous_classic_tracks()
        facts={path.relative_to(self.target).as_posix():(path.read_bytes(),path.stat().st_ino,path.stat().st_mtime_ns)
               for path in self.target.rglob('*') if path.is_file()}
        next(row for row in self.request['tracks'] if row['id']==17)['title']='Changed selected'
        next(row for row in self.request['track_extras'] if row['source_id']==17)['information_update_count']+=1
        captures=[]
        try:plan=self.selected([self.playlist],capture_calls=captures)
        except ValueError as exc:self.assertIn('Ambiguous CDJ track identities',str(exc))
        else:
            cdj_transaction.commit(plan);after=read_library(self.target,self.token)
            self.assertEqual(next(song.title for song in after.songs if song.source_id=='17'),'Changed selected')
            self.assertTrue(any(row['source_id']==18 for row in after.catalog['classic_track_rows']),
                            'Unselected Classic raw row was silently dropped')
            self.fail('Catalog planner accepted ambiguous native track IDs')
        self.assertEqual(captures,[])
        self.assertEqual({path.relative_to(self.target).as_posix() for path in self.target.rglob('*') if path.is_file()},set(facts))
        for name,(contents,inode,mtime) in facts.items():
            current=self.target/name
            self.assertTrue(current.read_bytes()==contents,'Refused edit changed bytes: '+name)
            self.assertEqual((current.stat().st_ino,current.stat().st_mtime_ns),(inode,mtime))

    def test_ambiguous_classic_track_ids_refuse_delete_and_settings_before_render(self):
        native=self._ambiguous_classic_tracks()
        selected=next(p.id for p in native.playlists if p.title==self.playlist.name)
        facts={path.relative_to(self.target).as_posix():(path.read_bytes(),path.stat().st_ino,path.stat().st_mtime_ns)
               for path in self.target.rglob('*') if path.is_file()}
        with mock.patch('soundbox.cdj_delete.run_renderer',side_effect=AssertionError('Rendered ambiguous Delete')), \
                mock.patch('soundbox.cdj_export.run_renderer',side_effect=AssertionError('Rendered ambiguous settings')):
            with self.assertRaisesRegex(ValueError,'Ambiguous CDJ track identities'):
                cdj_export.plan_playlist_delete(self.target,[selected],token=self.token,volume_uuid=self.volume,
                    recovery_root=self.recovery,expected_catalog_files=dict(native.files))
            with self.assertRaisesRegex(ValueError,'Ambiguous CDJ track identities'):
                cdj_export.plan_settings(self.target,{'device_name':'Changed'},token=self.token,
                    volume_uuid=self.volume,recovery_root=self.recovery)
        self.assertEqual({path.relative_to(self.target).as_posix() for path in self.target.rglob('*') if path.is_file()},set(facts))
        for name,(contents,inode,mtime) in facts.items():
            current=self.target/name
            self.assertTrue(current.read_bytes()==contents,'Refused operation changed bytes: '+name)
            self.assertEqual((current.stat().st_ino,current.stat().st_mtime_ns),(inode,mtime))

    def _ambiguous_classic_playlists(self):
        import struct
        from soundbox.cdj_pdb import audit
        self.extra_track('18')
        keep=Playlist('Unselected playlist peer',[],keys=['18'],pid='playlist-peer')
        self.lib.playlists.insert(0,keep)
        cdj_transaction.commit(self.selected([keep,self.playlist]))
        initial=read_library(self.target,self.token)
        selected_id=int(next(row.id for row in initial.playlists if row.title==self.playlist.name))
        peer_id=int(next(row.id for row in initial.playlists if row.title==keep.name))
        path=self.target/DATABASE_FILES[0];raw=path.read_bytes();edited=bytearray(raw)
        report=audit(raw);size=report['page_size'];patched={7:0,8:0}
        # Only live native playlist/entry slots change. The two distinct raw
        # playlists now collide, while their independent Plus peers stay valid.
        for kind,identity_offset in ((7,12),(8,8)):
            table=next(row for row in report['tables'] if row['type']==kind)
            for page in table['pages']:
                if page['flags']&0x40:continue
                start=page['index']*size
                for slot in range(page['slots']):
                    group,within=divmod(slot,16);end=start+size-group*36
                    if not struct.unpack_from('<H',raw,end-4)[0]&(1<<within):continue
                    at=start+40+struct.unpack_from('<H',raw,end-6-within*2)[0]
                    if struct.unpack_from('<I',raw,at+identity_offset)[0]!=peer_id:continue
                    struct.pack_into('<I',edited,at+identity_offset,selected_id);patched[kind]+=1
        self.assertEqual(patched,{7:1,8:1})
        self.assertEqual(len(edited),len(raw));self.assertEqual(audit(edited)['issues'],[])
        path.write_bytes(edited);native=read_library(self.target,self.token)
        # Read-only diagnostics retain both raw rows rather than hiding damage.
        colliding=[row for row in native.catalog['classic_playlists'] if int(row['id'])==selected_id]
        self.assertEqual({row['title'] for row in colliding},{keep.name,self.playlist.name})
        self.assertEqual(len(colliding),2)
        self.assertEqual(len({row['id'] for row in native.catalog['playlists']}),len(native.catalog['playlists']))
        return native

    def test_ambiguous_classic_playlist_ids_refuse_edits_without_losing_a_peer(self):
        self._ambiguous_classic_playlists()
        facts={path.relative_to(self.target).as_posix():(path.read_bytes(),path.stat().st_ino,path.stat().st_mtime_ns)
               for path in self.target.rglob('*') if path.is_file()}
        next(row for row in self.request['tracks'] if row['id']==17)['title']='Changed selected'
        next(row for row in self.request['track_extras'] if row['source_id']==17)['information_update_count']+=1
        captures=[]
        try:plan=self.selected([self.playlist],capture_calls=captures)
        except ValueError as exc:self.assertIn('Ambiguous CDJ playlist identities',str(exc))
        else:
            cdj_transaction.commit(plan);after=read_library(self.target,self.token)
            self.assertTrue(any(row['title']=='Unselected playlist peer' for row in after.catalog['classic_playlists']),
                            'Unselected Classic playlist was silently dropped')
            self.fail('Catalog planner accepted ambiguous native playlist IDs')
        self.assertEqual(captures,[])
        self.assertEqual({path.relative_to(self.target).as_posix() for path in self.target.rglob('*') if path.is_file()},set(facts))
        for name,(contents,inode,mtime) in facts.items():
            current=self.target/name
            self.assertEqual(current.read_bytes(),contents,'Refused edit changed bytes: '+name)
            self.assertEqual((current.stat().st_ino,current.stat().st_mtime_ns),(inode,mtime))

    def test_ambiguous_classic_playlist_ids_refuse_delete_and_settings_before_render(self):
        native=self._ambiguous_classic_playlists()
        selected=next(row.id for row in native.playlists if row.title==self.playlist.name)
        facts={path.relative_to(self.target).as_posix():(path.read_bytes(),path.stat().st_ino,path.stat().st_mtime_ns)
               for path in self.target.rglob('*') if path.is_file()}
        with mock.patch('soundbox.cdj_delete.run_renderer',side_effect=AssertionError('Rendered ambiguous Delete')), \
                mock.patch('soundbox.cdj_export.run_renderer',side_effect=AssertionError('Rendered ambiguous settings')):
            with self.subTest(operation='delete'):
                with self.assertRaisesRegex(ValueError,'Ambiguous CDJ playlist identit'):
                    cdj_export.plan_playlist_delete(self.target,[selected],token=self.token,volume_uuid=self.volume,
                        recovery_root=self.recovery,expected_catalog_files=dict(native.files))
            with self.subTest(operation='settings'):
                with self.assertRaisesRegex(ValueError,'Ambiguous CDJ playlist identit'):
                    cdj_export.plan_settings(self.target,{'device_name':'Changed'},token=self.token,
                        volume_uuid=self.volume,recovery_root=self.recovery)
        self.assertEqual({path.relative_to(self.target).as_posix() for path in self.target.rglob('*') if path.is_file()},set(facts))
        for name,(contents,inode,mtime) in facts.items():
            current=self.target/name
            self.assertEqual(current.read_bytes(),contents,'Refused operation changed bytes: '+name)
            self.assertEqual((current.stat().st_ino,current.stat().st_mtime_ns),(inode,mtime))

    def test_standalone_initial_export_has_no_synthetic_playlist_and_is_a_true_noop(self):
        unsafe = Track('outside-library','Unsafe','Fixture',(self.target/'source.wav').as_uri(),source_uuid='fixture')
        with self.assertRaisesRegex(RuntimeError,'source'), mock.patch('soundbox.cdj_source.capture_metadata') as capture:
            cdj_export.plan_export(self.lib,[],self.target,token=self.token,volume_uuid=self.volume,
                                  recovery_root=self.recovery,standalone=(unsafe,))
        capture.assert_not_called()
        first = self.standalone(); cdj_transaction.commit(first)
        view = read_library(self.target,self.token)
        self.assertEqual(len(view.songs),1)
        self.assertEqual(view.playlists,())
        original = Path.open
        def no_device_media(path,*args,**kwargs):
            if path.is_relative_to(self.target/'Contents') or path.is_relative_to(self.target/'PIONEER/USBANLZ'):
                raise AssertionError('Retained media was read')
            return original(path,*args,**kwargs)
        with mock.patch.object(Path,'open',no_device_media), mock.patch('soundbox.cdj_incremental.acquire_source',side_effect=AssertionError('Source acquired again')):
            again = self.standalone()
        self.assertFalse(again.requires_commit)
        self.assertEqual(again.changes,())

    def test_interrupted_standalone_intent_resumes_from_local_receipt_without_a_playlist(self):
        first = self.standalone()
        class Crash(BaseException): pass
        with self.assertRaises(Crash):
            cdj_transaction.commit(first,on_progress=lambda *_:(_ for _ in ()).throw(Crash()))
        with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=lambda *_a,**_k:deepcopy(self.request)):
            retry = cdj_export.plan_export(self.lib,[],self.target,token=self.token,
                volume_uuid=self.volume,recovery_root=self.recovery)
        self.plans.append(retry);cdj_transaction.commit(retry)
        view = read_library(self.target,self.token)
        self.assertEqual((len(view.songs),len(view.playlists)),(1,0))
        self.assertEqual(retry.manifest['standalone'][0]['track_id'],'17')

    def test_standalone_incremental_preserves_native_and_managed_playlists(self):
        first = self.plan(); cdj_transaction.commit(first)
        before = read_library(self.target,self.token)
        again = self.standalone(); cdj_transaction.commit(again)
        after = read_library(self.target,self.token)
        self.assertEqual(after.playlists,before.playlists)
        self.assertEqual(after.songs,before.songs)
        self.assertFalse(again.requires_commit)

    def test_read_only_native_snapshot_uses_captured_settings_and_playlist_order(self):
        snapshot = read_library(self.fixture/'native',(self.fixture/'native').stat().st_dev)
        self.assertEqual(len(snapshot.playlists),1)
        self.assertEqual(len(snapshot.playlists[0].entries),5)
        self.assertEqual(dict(snapshot.display)['waveform_color'],'RGB')
        self.assertEqual(dict(snapshot.display)['waveform_position'],'LEFT')
        self.assertFalse(snapshot.managed)

    def test_classic_only_snapshot_needs_no_manual_conversion(self):
        shutil.copytree(self.fixture/'native/PIONEER',self.target/'PIONEER')
        (self.target/DATABASE_FILES[2]).unlink()
        snapshot = read_library(self.target,self.token)
        self.assertEqual(len(snapshot.playlists[0].entries),5)
        self.assertIsNone(snapshot.background_plus)
        self.assertIsNotNone(snapshot.background_classic)
        plan = self.plan()
        self.assertTrue((plan.candidate/DATABASE_FILES[2]).is_file())
        self.assertTrue(plan.replaces_native_library)

    def test_display_reads_a_stable_native_wal_without_touching_the_usb(self):
        import base64,re,zlib,hashlib
        from sqlcipher3 import dbapi2 as sqlcipher
        shutil.copytree(self.fixture/'native/PIONEER',self.target/'PIONEER')
        source=KEY_SOURCE.read_text()
        blob=re.search(r'const BLOB: &str = "([^"]+)";',source).group(1)
        xor=re.search(r'const XOR_KEY: &\[u8\] = b"([^"]+)";',source).group(1).encode()
        decoded=base64.b85decode(blob)
        key=zlib.decompress(bytes(byte^xor[i%len(xor)] for i,byte in enumerate(decoded))).decode()
        db=sqlcipher.connect(self.target/DATABASE_FILES[2])
        try:
            db.execute("PRAGMA key='"+key.replace("'","''")+"'")
            db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute("UPDATE property SET deviceName='Native WAL name'");db.commit()
            paths=[p for p in self.target.rglob('*') if p.is_file()]
            before={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
            view=read_library(self.target,self.token,snapshot_only=True)
            self.assertEqual(view.name,'Native WAL name')
            self.assertEqual(before,{p:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths})
            with self.assertRaisesRegex(ValueError,'SQLite'):read_library(self.target,self.token)
        finally:db.close()

    def test_plus_only_display_does_not_require_classic_or_ext_catalogs(self):
        path=self.target/DATABASE_FILES[2];path.parent.mkdir(parents=True)
        shutil.copyfile(self.fixture/'native'/DATABASE_FILES[2],path)
        native=read_library(self.target,self.token)
        self.assertGreater(len(native.songs),0)
        self.assertEqual(native.catalog['classic_track_rows'],[])
        self.assertEqual(native.catalog['classic_tags'],[])

    def test_unmanaged_rekordbox_catalog_is_preserved_without_reading_its_media(self):
        shutil.copytree(self.fixture/'native/PIONEER',self.target/'PIONEER')
        before=read_library(self.target,self.token)
        original=Path.open
        def guarded(path,*args,**kwargs):
            if path.is_relative_to(self.target/'Contents') or path.is_relative_to(self.target/'PIONEER/USBANLZ'):
                raise AssertionError('An unrelated native payload was read')
            return original(path,*args,**kwargs)
        with mock.patch.object(Path,'open',guarded):
            plan=self.plan()
            cdj_transaction.commit(plan)
        after=read_library(self.target,self.token)
        for playlist in before.playlists:
            retained=next(p for p in after.playlists if p.id==playlist.id)
            self.assertEqual(retained,playlist)
        for song in before.songs:
            self.assertEqual(next(s for s in after.songs if s.id==song.id),song)
        self.assertTrue(all(not c.path.startswith('Contents/') or c.old_sha256 is None for c in plan.changes))
        self.assertTrue(plan.manifest['foreign_playlists'])

    def test_rekordbox_can_add_a_playlist_between_soundbox_exports(self):
        first=self.plan();cdj_transaction.commit(first)
        old_manifest=(self.target/cdj_transaction.MANIFEST).read_bytes()
        second_source=self.root/'native-source'/'source.wav';second_source.parent.mkdir();shutil.copyfile(self.fixture/'source.wav',second_source)
        extra_track=Track('18','Native addition','Fixture Artist',second_source.as_uri(),source_uuid='external-uuid')
        self.lib.tracks_by_id['18']=extra_track
        native_playlist=Playlist('Native playlist',[],keys=['18'],pid='native')
        self.lib.playlists.append(native_playlist)
        request=deepcopy(self.request)
        row=deepcopy(request['tracks'][0]);row.update(id=18,title='Native addition',source_path=str(second_source))
        extra=deepcopy(request['track_extras'][0]);extra['source_id']=18
        request['tracks']=[row];request['track_extras']=[extra]
        with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=lambda *_a,**_k:deepcopy(request)):
            external=cdj_export.plan_export(self.lib,[native_playlist],self.target,token=self.token,
                volume_uuid=self.volume,recovery_root=self.recovery,additive=True)
        self.plans.append(external);cdj_transaction.commit(external)
        # A native exporter updates the catalogs, without updating our manifest.
        (self.target/cdj_transaction.MANIFEST).write_bytes(old_manifest)
        before=read_library(self.target,self.token)
        native=next(p for p in before.playlists if p.title=='Native playlist')
        native_song=next(s for s in before.songs if s.title=='Native addition')
        original=Path.open
        def guard(path,*args,**kwargs):
            if path.is_relative_to(self.target/'Contents') or path.is_relative_to(self.target/'PIONEER/USBANLZ'):
                raise AssertionError('Retained native media was read')
            return original(path,*args,**kwargs)
        self.playlist.keys=['17']
        with mock.patch.object(Path,'open',guard),mock.patch('soundbox.cdj_incremental.acquire_source',side_effect=AssertionError('Unchanged source acquired')):
            update=self.plan();cdj_transaction.commit(update)
        after=read_library(self.target,self.token)
        self.assertEqual(next(p for p in after.playlists if p.id==native.id),native)
        self.assertEqual(next(s for s in after.songs if s.id==native_song.id),native_song)
        self.assertTrue(all(c.path in DATABASE_FILES for c in update.changes))
        self.assertFalse(any(p.lstrip('/') in update.manifest['files'] for p in (native_song.path,native_song.analysis)))

    def test_changed_native_counter_reserves_fresh_audio_and_analysis_then_reuses_them(self):
        first = self.selected([self.playlist])
        cdj_transaction.commit(first)
        original = read_library(self.target, self.token).songs[0]
        (self.target / cdj_transaction.MANIFEST).unlink()
        audio = self.target / original.path.lstrip('/')
        analysis = self.target / original.analysis.lstrip('/')
        analysis.write_bytes(b'foreign analysis')
        protected = {path: path.read_bytes() for path in (audio, *analysis.parent.iterdir())}
        self.request['track_extras'][0]['information_update_count'] += 1
        update = self.selected([self.playlist])
        cdj_transaction.commit(update)
        song, = read_library(self.target, self.token).songs
        self.assertEqual(song.id, original.id)
        self.assertNotEqual(song.path, original.path)
        self.assertNotEqual(song.analysis, original.analysis)
        self.assertEqual({path: path.read_bytes() for path in protected}, protected)
        with mock.patch('soundbox.cdj_incremental.acquire_source', side_effect=AssertionError('recopy')):
            repeated = self.selected([self.playlist])
        self.assertFalse(repeated.changes)

    def test_native_audio_is_reused_on_first_soundbox_drop_without_a_usb_hash(self):
        first=self.plan();cdj_transaction.commit(first);first.close()
        (self.target/cdj_transaction.MANIFEST).unlink()
        original=Path.open
        def guard(path,*args,**kwargs):
            if path.is_relative_to(self.target/'Contents'):raise AssertionError('Native USB audio was read')
            return original(path,*args,**kwargs)
        # A metadata edit still retains the native song by its source identity.
        self.request['tracks'][0]['title']='SoundBox display title'
        with mock.patch.object(Path,'open',guard):
            adopted=self.plan();cdj_transaction.commit(adopted)
        self.assertEqual(adopted.tracks,1)
        self.assertEqual(adopted.playlists,1)
        self.assertFalse(any(c.path.startswith('Contents/') for c in adopted.changes))
        self.assertEqual(read_library(self.target,self.token).songs[0].title,'SoundBox display title')

    def test_different_desktop_library_source_ids_and_tags_do_not_replace_each_other(self):
        self.request['my_tags']=[dict(id=1,seq=0,name='Original category',attribute=1,parent=0),dict(id=2,seq=0,name='Original tag',attribute=0,parent=1)]
        self.request['tracks'][0]['my_tags']=[2]
        first=self.plan();cdj_transaction.commit(first)
        original=read_library(self.target,self.token).songs[0]
        self.lib.source_library_id='43';self.request['db_id']=43
        self.request['tracks'][0]['title']='Other library recording'
        self.playlist.name='Other library playlist';self.playlist.pid='other-library'
        self.request['my_tags'][0]['name']='Different category';self.request['my_tags'][1]['name']='Different tag'
        second=self.plan();cdj_transaction.commit(second)
        view=read_library(self.target,self.token)
        self.assertEqual(len(view.songs),2)
        self.assertEqual(next(s for s in view.songs if s.id==original.id),original)
        newer=next(s for s in view.songs if s.source_db_id=='43')
        self.assertNotEqual(newer.path,original.path)
        self.assertEqual((original.info['myTags'],newer.info['myTags']),('Original tag','Different tag'))
        self.assertEqual({t['name'] for t in view.catalog['native_tags']},{'Original category','Original tag','Different category','Different tag'})

    def test_mixed_native_catalogs_cannot_supersede_pending_export(self):
        cdj_transaction.commit(self.plan())
        self.playlist.name = 'External revision'
        classic = DATABASE_FILES[0]
        external = (self.plan().candidate / classic).read_bytes()
        self.playlist.name = 'Pending revision'
        pending = self.plan()

        class Crash(BaseException):
            pass

        write = cdj_transaction.CdjSession.atomic_write

        def interrupt(session, path, *args, **kwargs):
            write(session, path, *args, **kwargs)
            if path == self.target / cdj_transaction.JOURNAL:
                raise Crash()

        with mock.patch.object(cdj_transaction.CdjSession, 'atomic_write', interrupt):
            with self.assertRaises(Crash):
                cdj_transaction.commit(pending)
        (self.target / classic).write_bytes(external)
        native = read_library(self.target, self.token, allow_pending=True)
        self.assertTrue(native.catalog['divergent_playlists'])

        def evidence():
            return {p: (p.stat().st_ino, p.read_bytes())
                    for root in (self.target, self.recovery) for p in root.rglob('*') if p.is_file()}

        before = evidence()
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                session = cdj_transaction.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
                with self.assertRaisesRegex(RuntimeError, 'native catalogs disagree'):
                    cdj_transaction.recover(session, self.recovery, dry_run=dry_run, retain_new=True)
                self.assertEqual(evidence(), before)

    def test_newer_native_export_supersedes_interrupted_soundbox_work_without_media_reads(self):
        first=self.plan();cdj_transaction.commit(first)
        self.playlist.keys=['17'];interrupted=self.plan()
        class Crash(BaseException):pass
        with self.assertRaises(Crash):
            cdj_transaction.commit(interrupted,on_progress=lambda *_:(_ for _ in ()).throw(Crash()))
        # The foreign native export has its own coherent catalogs, ignoring
        # SoundBox's journal, as rekordbox normally does.
        newer=self.root/'newer-native';shutil.copytree(self.fixture/'native/PIONEER',newer/'PIONEER')
        for path in DATABASE_FILES:shutil.copyfile(newer/path,self.target/path)
        expected={p:(self.target/p).read_bytes() for p in DATABASE_FILES}
        original=Path.open
        def guard(path,*args,**kwargs):
            if path.is_relative_to(self.target/'Contents') or path.is_relative_to(self.target/'PIONEER/USBANLZ'):
                raise AssertionError('Recovery read another export’s media')
            return original(path,*args,**kwargs)
        session=cdj_transaction.CdjSession(self.target,[],token=self.token,volume_uuid=self.volume)
        with mock.patch.object(Path,'open',guard):cdj_transaction.recover(session,self.recovery,retain_new=True)
        self.assertFalse((self.target/cdj_transaction.JOURNAL).exists())
        self.assertEqual({p:(self.target/p).read_bytes() for p in DATABASE_FILES},expected)
        self.assertTrue(cdj_transaction.reusable_proof(session,self.recovery)['selection'])

    def test_matching_native_record_needs_no_source_acquisition_or_media_preparation(self):
        first=self.plan();cdj_transaction.commit(first);first.close()
        (self.target/cdj_transaction.MANIFEST).unlink()
        with mock.patch('soundbox.cdj_incremental.acquire_source',side_effect=AssertionError('Native song was acquired')):
            adopted=self.plan()
        self.assertFalse(any(c.path.startswith(('Contents/','PIONEER/USBANLZ/')) for c in adopted.changes))
        self.assertTrue(adopted.requires_commit)
        cdj_transaction.commit(adopted)
        self.assertEqual(adopted.manifest['track_inputs']['17']['baseline'],'native catalog inventory')
        with mock.patch('soundbox.cdj_incremental.acquire_source',side_effect=AssertionError('Native song was acquired')):
            repeat=self.plan()
        self.assertEqual(repeat.changes,())
        self.assertFalse(repeat.requires_commit)

    def test_browse_and_my_settings_save_only_small_preferences_in_both_formats(self):
        shutil.copytree(self.fixture/'native/PIONEER',self.target/'PIONEER')
        before=read_library(self.target,self.token)
        from soundbox import my_settings
        current=my_settings.values(before.files)
        current['MYSETTING.DAT']['tempo_range']='wide'
        changes=dict(categories=[2,3,4,11,17,19,20,27,24],sorts=[25,26,5,11,22,2],sub_column=11,
                     colors={'8':'Energy'},my_settings=current)
        original=Path.open
        def guard(path,*args,**kwargs):
            if path.is_relative_to(self.target/'Contents') or path.is_relative_to(self.target/'PIONEER/USBANLZ'):
                raise AssertionError('Settings operation inspected media')
            return original(path,*args,**kwargs)
        with mock.patch.object(Path,'open',guard):
            plan=cdj_export.plan_settings(self.target,changes,token=self.token,volume_uuid=self.volume,recovery_root=self.recovery)
            self.plans.append(plan);cdj_transaction.commit(plan)
        after=read_library(self.target,self.token)
        self.assertEqual(after.songs,before.songs);self.assertEqual(after.playlists,before.playlists)
        self.assertEqual(my_settings.values(after.files)['MYSETTING.DAT']['tempo_range'],'wide')
        self.assertEqual(dict(after.preferences['colors'])[8],'Energy')
        self.assertEqual(after.preferences['sub_column'],11)
        self.assertTrue(all(c.path in DATABASE_FILES or c.path=='PIONEER/MYSETTING.DAT' for c in plan.changes))
        from soundbox.cdj_usb import digest
        raw=dict(after.files)['PIONEER/rekordbox/export.pdb']
        from soundbox.cdj_pdb import audit
        self.assertFalse(audit(raw)['issues'])
        for kind,key in ((17,'categories'),(18,'sorts')):
            rows=after.preferences['classic_browse'][kind-16]
            actual=[]
            for row in rows:
                menu=int.from_bytes(bytes(row[:2]),'little')
                seq=int.from_bytes(bytes(row[6:8]),'little') if kind==17 else row[5]
                hidden=bool(row[5]&1) if kind==17 else bool(row[4]&1)
                if not hidden:actual.append((seq,menu))
            self.assertEqual([menu for _,menu in sorted(actual)],changes[key])
        noop=cdj_export.plan_settings(self.target,changes,token=self.token,volume_uuid=self.volume,recovery_root=self.recovery)
        self.plans.append(noop)
        self.assertFalse(any(c.path.startswith('PIONEER/MYSETTING') for c in noop.changes))
        self.assertEqual(digest(dict(before.files)['PIONEER/djprofile.nxs']),digest(dict(after.files)['PIONEER/djprofile.nxs']))

    def test_new_usb_exports_both_formats_exact_audio_and_fresh_cues_then_noops(self):
        plan = self.plan()
        self.assertEqual((plan.tracks,plan.playlists),(1,1))
        self.assertEqual(len(plan.manifest['view']['playlists'][-1]['entries']),2)
        output = plan.candidate
        # A blank target with no requested profile gets only display defaults.
        self.assertEqual({name for name in PROFILE_FILES if (output/'PIONEER'/name).is_file()},
                         {'DEVSETTING.DAT'})
        rows = sql_rows(output/DATABASE_FILES[2],KEY_SOURCE)['tables']
        self.assertEqual(len(rows['content']),1)
        self.assertEqual(len(rows['playlist_content']),2)
        self.assertEqual({c['inUsec'] for c in rows['cue']},{12_345_000,23_456_000})
        analysis = output/rows['content'][0]['analysisDataFilePath'].lstrip('/')
        self.assertEqual({(c['kind'],c['position_ms']) for c in read_cues(analysis)},
                         {('memory',12345),('hot',23456)})
        payload = output/rows['content'][0]['path'].lstrip('/')
        self.assertEqual(cdj_transaction._hash_file(payload),cdj_transaction._hash_file(self.fixture/'source.wav'))
        cdj_transaction.commit(plan)
        plan.close()
        before = (self.target/cdj_transaction.MANIFEST).read_bytes()
        second = self.plan()
        self.assertEqual(second.changes,())
        cdj_transaction.commit(second)
        self.assertEqual((self.target/cdj_transaction.MANIFEST).read_bytes(),before)
        self.assertFalse(cdj_export.status_hint(self.lib,self.target,token=self.token,volume_uuid=self.volume))
        verified = cdj_export.verify(self.target,token=self.token,volume_uuid=self.volume,deep=True)
        self.assertFalse(verified['managed_issues'])

    def test_existing_profiles_are_byte_preserved_and_settings_edit_updates_both(self):
        shutil.copytree(self.fixture/'native/PIONEER',self.target/'PIONEER')
        profiles = {n:(self.target/'PIONEER'/n).read_bytes() for n in PROFILE_FILES}
        plan = self.plan()
        for name,raw in profiles.items():
            self.assertEqual((plan.candidate/'PIONEER'/name).read_bytes(),raw)
        cdj_transaction.commit(plan)
        settings = cdj_export.plan_settings(self.target,{'device_name':'Fixture USB','background_plus':7,
                    'background_classic':4,'waveform_position':'CENTER'},token=self.token,
                    volume_uuid=self.volume,recovery_root=self.recovery)
        self.plans.append(settings)
        self.assertTrue(all(c.path in DATABASE_FILES or c.path=='PIONEER/DEVSETTING.DAT' for c in settings.changes))
        cdj_transaction.commit(settings)
        after = read_library(self.target,self.token)
        self.assertEqual(after.name,'Fixture USB')
        self.assertEqual(after.background_classic,4)
        self.assertEqual(after.background_plus,7)
        self.assertEqual(dict(after.display)['waveform_position'],'CENTER')
        for name in PROFILE_FILES[1:]:
            self.assertEqual((self.target/'PIONEER'/name).read_bytes(),profiles[name])

    def test_late_source_metadata_change_cancels_preparation_without_usb_writes(self):
        changed = deepcopy(self.request)
        changed['source_revision']='newer-cue-or-grid'
        with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=[deepcopy(self.request),changed]):
            with self.assertRaisesRegex(ValueError,'changed during preparation'):
                cdj_export.plan_export(self.lib,[self.playlist],self.target,token=self.token,
                    volume_uuid=self.volume,recovery_root=self.recovery)
        self.assertEqual(list(self.target.iterdir()),[])

    def test_local_renderer_refuses_paths_outside_its_workspace(self):
        with self.assertRaisesRegex(RuntimeError,'local workspace'):
            run_renderer('render',self.root,self.fixture/'request.json',self.root/'candidate')


    def test_source_capture_rejects_cached_track_uuid_against_fresh_database(self):
        from soundbox.cdj_source import capture_metadata
        source = self.root/'master.db'
        source.write_bytes(b'explicit disposable source identity')
        self.lib.source = source
        db = mock.Mock()
        db.get_property.return_value = [SimpleNamespace(DBID='42')]
        db.get_cue.return_value = []
        db.get_my_tag.return_value = []
        db.get_content_file.return_value = []
        changed = SimpleNamespace(ID='17',UUID='different-native-uuid',rb_local_deleted=0)
        with mock.patch('soundbox.rekordbox_db._copy_stable_snapshot'), \
             mock.patch('pyrekordbox.Rekordbox6Database',return_value=db), \
             mock.patch('soundbox.rekordbox_db._content_rows',return_value=[changed]), \
             mock.patch('soundbox.rekordbox_db._read_tags',return_value=([],{})):
            with self.assertRaisesRegex(ValueError,'identity changed'):
                capture_metadata(self.lib,list(self.lib.tracks_by_id.values()))
        db.close.assert_called_once()

    def test_source_capture_requires_native_authority_for_imports_and_xml(self):
        from soundbox.cdj_source import capture_metadata
        self.lib.source_kind='rekordbox-xml'
        with self.assertRaisesRegex(ValueError,'native rekordbox library'):
            capture_metadata(self.lib,list(self.lib.tracks_by_id.values()))
        self.lib.source_kind='rekordbox-db'
        self.lib.tracks_by_id['17'].imported=True
        with self.assertRaisesRegex(ValueError,'native analysis and identity'):
            capture_metadata(self.lib,list(self.lib.tracks_by_id.values()))

    def test_source_capture_translates_logical_ids_but_keeps_logical_display_overrides(self):
        from dataclasses import replace
        from soundbox.cdj_source import capture_metadata
        original=self.lib.tracks_by_id['17'];logical=replace(original,track_id='sb-stable',source_native_id='17')
        self.lib.tracks_by_id={'sb-stable':logical};self.playlist.keys=['sb-stable','sb-stable']
        source=self.root/'master.db';source.write_bytes(b'explicit disposable source');self.lib.source=source
        row=SimpleNamespace(**dict.fromkeys(('ContentLink CueUpdated AnalysisUpdated TrackInfoUpdated BPM Length '
            'Rating ColorID ReleaseYear BitRate SampleRate FileSize TrackNo DiscNo BitDepth DJPlayCount Analysed').split(),0),
            ID='17',UUID=logical.source_uuid,FolderPath=str(logical.path),rb_local_deleted=0,
            Title='Native',Artist=None,Album=None,Genre=None,Label=None,Key=None,Commnt='',
            DateCreated='',ReleaseDate='',HotCueAutoLoad='on',DeliveryControl='on',ISRC='',AnalysisDataPath='native')
        db=mock.Mock();db.get_property.return_value=[SimpleNamespace(DBID='42')]
        db.get_cue.return_value=[];db.get_my_tag.return_value=[];db.get_content_file.return_value=[]
        current=Playlist(self.playlist.name,self.playlist.folder_path,['17','17'],self.playlist.pid)
        with mock.patch('soundbox.rekordbox_db._copy_stable_snapshot'), \
                mock.patch('pyrekordbox.Rekordbox6Database',return_value=db), \
                mock.patch('soundbox.rekordbox_db._content_rows',return_value=[row]) as content, \
                mock.patch('soundbox.rekordbox_db._read_tags',return_value=([],{})), \
                mock.patch('soundbox.rekordbox_db._active_track_ids',return_value={'17'}), \
                mock.patch('soundbox.rekordbox_db._read_playlists',return_value=[current]), \
                mock.patch('soundbox.cdj_source.resolve_dat_path',return_value=Path(original.source_analysis_path)):
            captured=capture_metadata(self.lib,[logical],titles={'sb-stable':'My title'},playlists=[self.playlist])
        self.assertEqual(content.call_args.args[1],{'17'})
        self.assertEqual(captured['tracks'][0]['id'],17)
        self.assertEqual(captured['tracks'][0]['title'],'My title')
        self.assertEqual(captured['track_extras'][0]['source_id'],17)

    def test_second_playlist_merges_only_new_inputs_and_retains_unrelated_bytes(self):
        from PIL import Image
        image = io.BytesIO();Image.new('RGB',(20,20),'red').save(image,format='JPEG')
        art = SimpleNamespace(export_image_snapshot=lambda _tid:image.getvalue())
        def plan(selected, request, **kwargs):
            def capture(_lib, tracks, **_kwargs):
                value = deepcopy(request)
                ids = [int(t.track_id) for t in tracks]
                value['tracks'] = [next(t for t in value['tracks'] if t['id']==tid) for tid in ids]
                value['track_extras'] = [next(t for t in value['track_extras'] if t['source_id']==tid) for tid in ids]
                return value
            with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=capture):
                result = cdj_export.plan_export(self.lib,selected,self.target,token=self.token,
                    volume_uuid=self.volume,recovery_root=self.recovery,art_cache=art,**kwargs)
            self.plans.append(result)
            return result
        first = plan([self.playlist],self.request)
        cdj_transaction.commit(first)
        before = deepcopy(first.manifest)
        first.close()
        # A different source with the same filename exercises collision handling.
        second_source = self.root/'another/source.wav';second_source.parent.mkdir()
        shutil.copyfile(self.fixture/'source.wav',second_source)
        second_analysis = self.root/'second-analysis/ANLZ0000.DAT'
        second_analysis.parent.mkdir()
        for ext in ('DAT','EXT','2EX'):
            shutil.copyfile(Path(self.request['tracks'][0]['analysis_source']).with_suffix('.'+ext),
                            second_analysis.with_suffix('.'+ext))
        row = deepcopy(self.request['tracks'][0]);row.update(id=18,title='Second recording',
            source_path=str(second_source),genre='New genre',key='7A',analysis_source=str(second_analysis))
        extra = deepcopy(self.request['track_extras'][0]);extra['source_id']=18
        request = deepcopy(self.request);request['tracks'].append(row);request['track_extras'].append(extra)
        self.lib.tracks_by_id['18'] = Track('18','Second recording','Fixture Artist',second_source.as_uri(),
            source_uuid='second-native-uuid',source_analysis_path=row['analysis_source'])
        second = Playlist('Second',[],keys=['18','17','18'],pid='second')
        self.lib.playlists.append(second)
        old_assets = {self.target/path for path in before['files'] if path not in DATABASE_FILES
                      and path not in {'PIONEER/'+name for name in PROFILE_FILES}}
        forbidden = old_assets|{self.fixture/'source.wav',Path(self.request['tracks'][0]['analysis_source'])}
        original = Path.open
        def guard(path,*args,**kwargs):
            if path in forbidden:
                raise AssertionError(f'Retained payload was opened: {path}')
            return original(path,*args,**kwargs)
        with mock.patch.object(Path,'open',guard):
            addition = plan([second],request,additive=True)
        self.assertEqual(addition.playlists,2)
        self.assertEqual(addition.tracks,2)
        self.assertTrue(all(self.target/c.path not in old_assets for c in addition.changes))
        self.assertEqual(len([c for c in addition.changes if c.path.startswith('Contents/')]),1)
        self.assertFalse(any(c.path.startswith('PIONEER/Artwork/') for c in addition.changes))
        self.assertEqual(set(addition.manifest['track_inputs']),{'17','18'})
        # Old playlist ordering, fresh repeated membership and both format rows.
        view = addition.manifest['view']
        old = next(p for p in view['playlists'] if p['title']=='Ordered Fixture')
        new = next(p for p in view['playlists'] if p['title']=='Second')
        self.assertEqual(old['entries'],before['view']['playlists'][-1]['entries'])
        self.assertEqual([title for title,_ in new['entries']],['Second recording','Fixture Track','Second recording'])
        merged = sql_rows(addition.candidate/DATABASE_FILES[2],KEY_SOURCE)['tables']
        self.assertEqual(len(merged['content']),2)
        self.assertEqual(len(merged['cue']),4)
        self.assertEqual(len(merged['image']),1)
        with mock.patch.object(Path,'open',guard):
            cdj_transaction.commit(addition)
        self.assertFalse(cdj_export.verify(self.target,token=self.token,volume_uuid=self.volume,deep=True)['managed_issues'])
        # Repeating the drop never acquires audio or renders assets again.
        with mock.patch('soundbox.cdj_incremental.acquire_source',side_effect=AssertionError('Repeated acquisition')):
            unchanged = plan([second],request,additive=True)
        self.assertEqual(unchanged.changes,())

    def test_membership_only_update_reuses_assets_and_removes_a_playlist_without_clearing_collection(self):
        first = self.plan();cdj_transaction.commit(first);first.close()
        self.playlist.keys = ['17']
        with mock.patch('soundbox.cdj_incremental.acquire_source',side_effect=AssertionError('Membership read audio')):
            reordered = self.plan()
        self.assertTrue(all(c.path in DATABASE_FILES for c in reordered.changes))
        self.assertEqual(len(reordered.manifest['view']['playlists'][-1]['entries']),1)
        cdj_transaction.commit(reordered);reordered.close()
        self.lib.playlists = []
        empty = deepcopy(self.request);empty['tracks']=[];empty['track_extras']=[]
        with mock.patch('soundbox.cdj_source.capture_metadata',return_value=empty):
            removal = cdj_export.plan_export(self.lib,[],self.target,token=self.token,
                volume_uuid=self.volume,recovery_root=self.recovery)
        self.plans.append(removal)
        self.assertEqual((removal.tracks,removal.playlists),(1,0))
        self.assertFalse(any(c.path.startswith('Contents/') for c in removal.changes))
        cdj_transaction.commit(removal)
        self.assertEqual(len(read_library(self.target,self.token).songs),1)

    def test_selected_cue_update_changes_analysis_and_catalogs_without_copying_audio(self):
        first = self.plan();cdj_transaction.commit(first);first.close()
        self.request['tracks'][0]['cues'][0]['time_ms'] += 1
        self.request['track_extras'][0]['cue_update_count'] += 1
        changed = self.plan()
        self.assertFalse(any(c.path.startswith('Contents/') for c in changed.changes))
        row = changed.manifest['view']['track_rows'][0]
        self.assertIn(12346,{c['position_ms'] for c in read_cues(changed.candidate/row['analysis'].lstrip('/'))})
        cdj_transaction.commit(changed)
        self.assertFalse(cdj_export.verify(self.target,token=self.token,volume_uuid=self.volume,deep=True)['managed_issues'])

    def test_corrupted_pre_staged_audio_is_rejected_before_usb_changes(self):
        first = self.plan();cdj_transaction.commit(first);first.close()
        baseline = (self.target/cdj_transaction.MANIFEST).read_bytes()
        self.request['tracks'][0]['cues'][0]['time_ms'] += 1
        original = run_renderer
        def corrupt(command,root,*args,**kwargs):
            result = original(command,root,*args,**kwargs)
            if command=='render':
                request = json.loads(Path(args[0]).read_text())
                self.assertTrue(request['pre_staged'])
                with Path(request['tracks'][0]['source_path']).open('r+b') as stream:
                    stream.write(b'corrupt!')
            return result
        with mock.patch('soundbox.cdj_incremental.run_renderer',side_effect=corrupt):
            with self.assertRaisesRegex(ValueError,'differs from captured source'):
                self.plan()
        self.assertEqual((self.target/cdj_transaction.MANIFEST).read_bytes(),baseline)
        self.assertFalse((self.target/cdj_transaction.JOURNAL).exists())

    def test_pre_staging_cannot_smuggle_metadata_into_the_renderer(self):
        first = self.plan();cdj_transaction.commit(first);first.close()
        baseline = (self.target/cdj_transaction.MANIFEST).read_bytes()
        self.request['tracks'][0]['cues'][0]['time_ms'] += 1
        original = run_renderer
        def inject(command,root,*args,**kwargs):
            if command=='render':
                forbidden = Path(args[1])/'PIONEER/rekordbox'
                forbidden.mkdir(parents=True)
                (forbidden/'export.pdb').write_bytes(b'unexpected metadata')
            return original(command,root,*args,**kwargs)
        with mock.patch('soundbox.cdj_incremental.run_renderer',side_effect=inject):
            with self.assertRaisesRegex(RuntimeError,'pre-staging contains metadata'):
                self.plan()
        self.assertEqual((self.target/cdj_transaction.MANIFEST).read_bytes(),baseline)

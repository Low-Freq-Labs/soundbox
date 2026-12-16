"""Segmented artwork keeps actual file names, fixed pixels and native identities."""
from dataclasses import replace
import os
import unittest
from unittest import mock

from soundbox import stock_artwork as art
from tests import test_stock_artwork_capacity as fixtures


class StockArtworkSegments(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.StockArtworkCapacity()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture

    def publish(self, rendered):
        self.f.folder.mkdir(parents=True,exist_ok=True)
        for plan in rendered.ithmb_files:
            if not rendered.incremental:
                (self.f.folder/plan.relative_path.name).write_bytes(b''.join(row.path.read_bytes() for row in plan.segments))
            elif not plan.before_exists:
                (self.f.folder/plan.relative_path.name).write_bytes(b'')
        for write in rendered.range_writes:
            with (self.f.folder/write.relative_path.name).open('r+b') as stream:
                stream.seek(write.offset);stream.write(write.segment.path.read_bytes())
        (self.f.folder/'ArtworkDB').write_bytes(rendered.artwork_db)

    def assert_cover(self, slot, prepared):
        for fid,offset in slot.offsets:
            with (self.f.folder/slot.filename(fid)).open('rb') as stream:
                stream.seek(offset);pixels=stream.read(prepared.payload(fid).size)
            self.assertEqual(pixels,prepared.payload(fid).path.read_bytes())

    def test_full_relayout_and_noop_preserve_distinct_second_and_third_file_covers(self):
        tracks=self.f.tracks(3)
        with mock.patch.object(art,'ITHMB_PER_FILE_PERFORMANCE_BUDGET',80_000):
            first=self.f.render(tracks,{row.dbid:self.f.prepared[i] for i,row in enumerate(tracks)})
            self.publish(first)
            before=self.f.before()
            relayout=self.f.render(tracks,{})
            self.assertEqual(self.f.before(),before)
            self.publish(relayout)
            for slot,prepared in zip(relayout.slots,self.f.prepared):self.assert_cover(slot,prepared)
            stable=self.f.before()
            noop=art.render_incremental_stock_artwork(tracks,{},existing_artwork_dir=self.f.folder)
        self.assertFalse(noop.range_writes)
        self.assertFalse(noop.publish_artwork_db)
        self.assertEqual(self.f.before(),stable)
        self.assertEqual(noop.unique_images,3)
        art.validate_stock_artwork(noop,tracks)

    def test_same_offsets_in_different_files_are_distinct_and_missing_file_refuses(self):
        tracks=self.f.tracks(3)
        with mock.patch.object(art,'ITHMB_PER_FILE_PERFORMANCE_BUDGET',80_000):
            rendered=self.f.render(tracks,{row.dbid:self.f.prepared[i] for i,row in enumerate(tracks)})
        self.assertEqual([slot.offset(1029) for slot in rendered.slots],[0,0,0])
        self.assertEqual(len({slot.filename(1029) for slot in rendered.slots}),3)
        self.publish(rendered)
        raw,slots,files=art.read_stock_artwork_slots(self.f.folder)
        self.assertEqual(set(files),{plan.relative_path.name for plan in rendered.ithmb_files})
        self.assertEqual({slot.filename(1029) for slot in slots.values()}, {'F1029_1.ithmb','F1029_2.ithmb','F1029_3.ithmb'})
        self.assertEqual(art.declared_stock_artwork_filenames(raw),tuple(sorted(files,key=art.artwork_file_identity)))
        (self.f.folder/'F1029_2.ithmb').unlink()
        with self.assertRaisesRegex(art.StockArtworkError,'incomplete'):art.read_stock_artwork_slots(self.f.folder)

    def test_secondary_file_free_slot_is_reused_without_touching_current_references(self):
        tracks=self.f.tracks(3)
        with mock.patch.object(art,'ITHMB_PER_FILE_PERFORMANCE_BUDGET',80_000):
            self.publish(self.f.render(tracks,{row.dbid:self.f.prepared[i] for i,row in enumerate(tracks)}))
            retained=[tracks[0],tracks[2]]
            pruned=art.render_incremental_stock_artwork(retained,{},existing_artwork_dir=self.f.folder)
            self.publish(pruned)
            before=self.f.before()
            replacement=art.render_incremental_stock_artwork(retained,{101:self.f.prepared[1]},existing_artwork_dir=self.f.folder)
        self.assertEqual(self.f.before(),before)
        slot=next(row for row in replacement.slots if row.song_id==101)
        self.assertEqual(slot.filename(1029),'F1029_2.ithmb')
        self.assertFalse(any(row.format_id==1029 for row in replacement.range_writes))
        self.assertEqual(replacement.slots[1].filename(1029),'F1029_3.ithmb')
        art.validate_stock_artwork(replacement,retained)

    def test_validator_binds_filename_as_well_as_offset_and_refuses_alias_names(self):
        tracks=self.f.tracks(2)
        with mock.patch.object(art,'ITHMB_PER_FILE_PERFORMANCE_BUDGET',80_000):
            rendered=self.f.render(tracks,{101:self.f.prepared[0],102:self.f.prepared[1]})
        wrong=replace(rendered.slots[1],filenames=((1028,'F1028_1.ithmb'),(1029,'F1029_1.ithmb')))
        with self.assertRaisesRegex(art.StockArtworkError,'slot references'):
            art.validate_stock_artwork(replace(rendered,slots=(rendered.slots[0],wrong)),tracks)
        for name in ('../F1029_2.ithmb','F1029_02.ithmb','F1029_0.ithmb','F1029_4294967296.ithmb','F1029_2.ithmb/extra'):
            with self.subTest(name=name),self.assertRaises(art.StockArtworkError):art.artwork_file_identity(name)

    def test_multi_digit_segment_names_and_foreign_files_survive(self):
        from PIL import Image
        tracks=self.f.tracks(11)
        prepared={}
        for index,track in enumerate(tracks):
            path=self.f.root/f'cover-{index}.png'
            Image.new('RGB',(73,53),(index*20,64,128)).save(path)
            prepared[track.dbid]=self.f.cache.prepare(path)
        with mock.patch.object(art,'ITHMB_PER_FILE_PERFORMANCE_BUDGET',80_000):
            rendered=self.f.render(tracks,prepared)
            self.publish(rendered)
            self.assertEqual(rendered.slots[-1].filename(1029),'F1029_11.ithmb')
            for name in ('F9999_1.ithmb','F1028_not-managed.ithmb'):
                (self.f.folder/name).write_bytes(b'untouched')
            before=self.f.before()
            _raw,slots,_files=art.read_stock_artwork_slots(self.f.folder)
            self.assertEqual(slots[rendered.slots[-1].image_id].filename(1029),'F1029_11.ithmb')
            noop=art.render_incremental_stock_artwork(tracks,{},existing_artwork_dir=self.f.folder)
        self.assertFalse(noop.range_writes)
        self.assertEqual(self.f.before(),before)
        self.assert_cover(noop.slots[-1],prepared[tracks[-1].dbid])

    def test_relocated_multi_digit_filename_matches_pinned_binary_padding(self):
        from clickwheel.ipod.artworkdb_writer.artwork_writer import _write_mhod_string
        tracks=self.f.tracks(1)
        rendered=self.f.render(tracks,{101:self.f.prepared[0]})
        raw=next(iter(art._records(rendered.artwork_db)[1].values()))
        child=next(child for kind,child in art._children(raw) if kind==2)
        fid=art._u32(child,art._u32(child,4)+16)
        for ordinal in (9,10,99,100):
            filename=art.artwork_filename(fid,ordinal)
            child=art._relocate_child(child,filename,0)
            ni=art._u32(child,4);name=ni+art._u32(child,ni+4)
            self.assertEqual(child[name:],_write_mhod_string(3,':'+filename))
            self.assertEqual(len(child)%4,0)
            self.assertEqual(art._u32(child,8),len(child))
            self.assertEqual(art._u32(child,ni+8),len(child)-ni)

    def test_fixed_slot_reader_refuses_fifo_and_replaced_leaf_or_parent(self):
        self.f.seed(1)
        path=self.f.folder/'F1029_1.ithmb'
        size=self.f.prepared[0].payload(1029).size
        original=path.read_bytes()
        path.unlink();os.mkfifo(path)
        with self.assertRaises(art.StockArtworkError):art._read_pixel_slot(path,0,size)
        path.unlink();path.write_bytes(original)
        pread=os.pread
        for replace_parent in (False,True):
            def replaced(descriptor,count,offset):
                result=pread(descriptor,count,offset)
                if replace_parent:
                    moved=self.f.folder.with_name('old-artwork')
                    self.f.folder.rename(moved);self.f.folder.mkdir()
                    (self.f.folder/path.name).write_bytes(original)
                else:
                    path.rename(path.with_suffix('.previous'));path.write_bytes(original)
                return result
            with self.subTest(parent=replace_parent),mock.patch.object(os,'pread',side_effect=replaced),self.assertRaisesRegex(art.StockArtworkError,'changed'):
                art._read_pixel_slot(path,0,size)

    def test_default_classic_1250_to_1251_boundary_segments_without_reading_retained_pixels(self):
        from clickwheel.ipod.artworkdb_writer.artwork_writer import ArtworkEntry,_write_mhfd,_write_mhsd,_write_mhla,_write_mhlf
        cache=art.StockArtworkCache(self.f.root/'classic',profile=art.CLASSIC_PROFILE)
        prepared=cache.prepare(self.f.root/'2.png')
        formats=art.CLASSIC_FORMATS
        tracks=self.f.tracks(1251)
        entries=[];offsets={};names={}
        self.f.folder.mkdir(parents=True)
        for index,track in enumerate(tracks[:1250]):
            identity=100+index
            entry=ArtworkEntry(img_id=identity,song_id=track.dbid,art_hash=str(index),src_img_size=123,track_dbids=[track.dbid])
            entry.formats={fid:{'width':width,'height':height,'size':art._pixel_size(formats,fid)} for fid,(width,height) in formats.items()}
            entries.append(entry);offsets[identity]={fid:index*art._pixel_size(formats,fid) for fid in formats};names[identity]={fid:art.artwork_filename(fid) for fid in formats}
            track.mhii_link=identity;track.artwork_count=1;track.artwork_size=123
        for fid in formats:
            with (self.f.folder/art.artwork_filename(fid)).open('wb') as stream:stream.truncate(1250*art._pixel_size(formats,fid))
        mhli=art._segmented_mhli(entries,offsets,names)
        database=_write_mhfd([_write_mhsd(1,mhli),_write_mhsd(2,_write_mhla()),_write_mhsd(3,_write_mhlf(sorted(formats),{fid:art._pixel_size(formats,fid) for fid in formats}))],1350,b'')
        (self.f.folder/'ArtworkDB').write_bytes(database)
        before={path.name:(path.stat().st_size,path.stat().st_mtime_ns,path.stat().st_ino) for path in self.f.folder.iterdir()}
        self.assertEqual(art.ITHMB_PER_FILE_PERFORMANCE_BUDGET,256_000_000)
        self.assertEqual(before['F1060_1.ithmb'][0],256_000_000)
        with mock.patch.object(os,'pread',side_effect=AssertionError('Retained pixel read')):
            rendered=art.render_incremental_stock_artwork(tracks,{tracks[-1].dbid:prepared},existing_artwork_dir=self.f.folder)
        self.assertEqual({path.name:(path.stat().st_size,path.stat().st_mtime_ns,path.stat().st_ino) for path in self.f.folder.iterdir()},before)
        new=next(row for row in rendered.ithmb_files if row.relative_path.name=='F1060_2.ithmb')
        self.assertEqual(new.size,204_800);self.assertFalse(new.before_exists)
        self.assertEqual(rendered.slots[-1].filename(1060),'F1060_2.ithmb')
        self.assertEqual(rendered.slots[-1].offset(1060),0)
        self.assertEqual(rendered.unique_images,1251)
        art.validate_stock_artwork(rendered,tracks)

"""Concurrent native targets retain shared derivative lifetimes independently."""
import hashlib
import gc
import os
import stat
from pathlib import Path
from queue import Queue
from threading import Barrier, Event, Thread
import tempfile
import unittest
from unittest import mock

from soundbox import rockbox_media
from soundbox.rockbox_media import RockboxMediaCache
from tests import test_rockbox_media as fixtures


class SharedIpodMediaServices(unittest.TestCase):
    def setUp(self):
        area=self.enterContext(tempfile.TemporaryDirectory());self.root=Path(area).resolve()
        self.source=self.root/'source.mp3';fixtures._tagged_mp3(self.source)
        self.before=self.source.read_bytes();self.cache=RockboxMediaCache(self.root/'cache')
        self.other=RockboxMediaCache(self.cache.root);self.threads=[];self.releases=[]
        self.addCleanup(self.join_all)

    def join_all(self):
        for event in self.releases:event.set()
        for thread in self.threads:
            thread.join(4);self.assertFalse(thread.is_alive(),'Generated cache worker did not join')

    def assert_descriptors_closed(self, directory):
        for descriptor in (directory.root, directory.profile, directory.directory):
            with self.assertRaises(OSError):
                os.fstat(descriptor)

    def test_bounded_materialization_pins_three_directories_until_last_shared_lease(self):
        planned = self.cache.plan(self.source, title='Shared', artist='Fixture')
        first = self.cache.materialize(planned)
        owner = first._lease.entry
        directory = owner.directory
        self.assertIsNotNone(directory)
        descriptors = (directory.root, directory.profile, directory.directory)
        self.assertEqual(len(set(descriptors)), 3)
        for descriptor in descriptors:
            self.assertTrue(stat.S_ISDIR(os.fstat(descriptor).st_mode))
        second = self.other.prepare(self.source, title='Shared', artist='Fixture')
        self.assertIs(second._lease.entry.directory, directory)
        self.cache.discard(first)
        self.cache.clear()
        for descriptor in descriptors:
            os.fstat(descriptor)
        self.other.discard(second)
        self.assert_descriptors_closed(directory)
        self.assertIsNone(owner.directory)
        self.assertFalse(first.payload.exists())
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_abandoned_bounded_lease_closes_directory_descriptors_and_retires_payload(self):
        planned = self.cache.plan(self.source, title='Shared', artist='Fixture')
        prepared = self.cache.materialize(planned)
        directory = prepared._lease.entry.directory
        payload = prepared.payload
        del prepared
        gc.collect()
        self.assert_descriptors_closed(directory)
        self.assertFalse(payload.exists())
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_last_lease_foreign_refusal_closes_descriptors_and_retains_exact_root_proof(self):
        planned = self.cache.plan(self.source, title='Shared', artist='Fixture')
        prepared = self.cache.materialize(planned)
        owner = prepared._lease.entry
        directory = owner.directory
        root_proof = owner.session
        metadata = prepared.payload.parent / 'manifest.json'
        replacement = metadata.with_suffix('.foreign')
        replacement.write_bytes(metadata.read_bytes())
        replacement.replace(metadata)
        foreign = metadata.read_bytes(), metadata.stat().st_ino
        payload = prepared.payload.read_bytes()
        with self.assertRaises(RuntimeError):
            self.cache.discard(prepared)
        self.assert_descriptors_closed(directory)
        self.assertIsNone(owner.directory)
        self.assertIs(owner.session, root_proof)
        self.assertEqual((metadata.read_bytes(), metadata.stat().st_ino), foreign)
        self.assertEqual(prepared.payload.read_bytes(), payload)
        with self.assertRaises(RuntimeError):
            self.cache.clear()
        self.assertEqual((metadata.read_bytes(), metadata.stat().st_ino), foreign)
        self.assertEqual(prepared.payload.read_bytes(), payload)
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_failed_initial_entity_capture_closes_all_prepared_directory_descriptors(self):
        from soundbox import stock_delete
        capture = stock_delete.capture
        directories = []

        def fail_after_capture(session, relative, **kwargs):
            capture(session, relative, **kwargs)
            directories.append(session)
            raise RuntimeError('generated entity-capture fault')

        with mock.patch.object(stock_delete, 'capture', side_effect=fail_after_capture):
            with self.assertRaisesRegex(RuntimeError, 'generated entity-capture fault'):
                self.cache.prepare(self.source, title='Shared', artist='Fixture',
                                   _retain_directory=True)
        self.assertEqual(len(directories), 1)
        self.assert_descriptors_closed(directories[0])
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_eager_multi_song_preparation_does_not_retain_directory_descriptors(self):
        prepared = [self.cache.prepare(self.source, title=str(index), artist='Fixture')
                    for index in range(5)]
        self.assertTrue(all(item._lease.entry.directory is None for item in prepared))
        for item in prepared:
            self.cache.discard(item)
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_same_payload_materializes_once_and_survives_other_discard_and_clear(self):
        planned=self.cache.plan(self.source,title='Shared',artist='Fixture')
        results=Queue();holders={};ready={name:Event() for name in ('first','second')}
        releases={name:Event() for name in ready};self.releases.extend(releases.values())
        def work(name,cache):
            prepared=None
            try:
                prepared=cache.materialize(planned);holders[name]=prepared;ready[name].set()
                if not releases[name].wait(4):raise AssertionError('Generated derivative owner was not released')
                self.assertEqual(hashlib.sha256(prepared.payload.read_bytes()).hexdigest(),planned.payload_sha256)
                cache.discard(prepared);results.put(None)
            except BaseException as error:results.put(error)
        strip=rockbox_media._strip_embedded_pictures
        with mock.patch.object(rockbox_media,'_strip_embedded_pictures',wraps=strip) as transforms:
            first=Thread(target=work,args=('first',self.cache));self.threads.append(first);first.start()
            self.assertTrue(ready['first'].wait(3))
            second=Thread(target=work,args=('second',self.other));self.threads.append(second);second.start()
            self.assertTrue(ready['second'].wait(3))
            self.assertEqual(holders['first'].payload,holders['second'].payload)
            self.assertEqual(transforms.call_count,1)
            releases['first'].set();first.join(3);self.assertFalse(first.is_alive())
            self.cache.clear();self.assertTrue(holders['second'].payload.is_file())
            releases['second'].set();second.join(3);self.assertFalse(second.is_alive())
        for _ in range(2):self.assertIsNone(results.get(timeout=1))
        self.assertFalse(holders['second'].payload.exists())
        self.assertEqual(self.source.read_bytes(),self.before)

    def test_cache_parent_alias_shares_exact_payload_leases_across_instances(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        other = RockboxMediaCache(alias / 'cache')
        first = self.cache.prepare(self.source, title='Shared', artist='Fixture')
        second = other.prepare(self.source, title='Shared', artist='Fixture')
        self.assertIs(first._lease.entry, second._lease.entry)
        self.assertEqual(first.payload, second.payload)
        digest = hashlib.sha256(first.payload.read_bytes()).hexdigest()
        other.discard(second)
        other.clear()
        self.assertEqual(hashlib.sha256(first.payload.read_bytes()).hexdigest(), digest)
        self.cache.discard(first)
        self.assertFalse(first.payload.exists())
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_read_only_phase_exit_refuses_new_ancestor_alias_with_native_and_fallback_proof(self):
        for native in (True, False):
            with self.subTest(native=native):
                prepared = self.cache.prepare(self.source, title='Shared', artist='Fixture')
                owner = prepared._lease.entry
                original = self.root
                moved = self.root.with_name(self.root.name + '-moved')
                proof = rockbox_media.fcntl.F_GETPATH if native else None
                try:
                    with mock.patch.object(rockbox_media.fcntl, 'F_GETPATH', proof):
                        with self.assertRaises(RuntimeError):
                            with rockbox_media._entry_directory(owner.session, prepared.payload.parent):
                                original.rename(moved)
                                original.symlink_to(moved, target_is_directory=True)
                                self.assertEqual(prepared.payload.read_bytes(),
                                                 (moved / prepared.payload.relative_to(original)).read_bytes())
                finally:
                    if original.is_symlink():
                        original.unlink()
                        moved.rename(original)
                self.assertEqual(self.source.read_bytes(), self.before)
                self.assertTrue(prepared.payload.exists())
                self.cache.discard(prepared)
                self.assertFalse(prepared.payload.exists())

    def test_different_entries_transform_concurrently_without_global_io_lock(self):
        barrier=Barrier(2);results=Queue();strip=rockbox_media._strip_embedded_pictures
        def transform(path):
            barrier.wait(3)
            return strip(path)
        def work(title):
            try:results.put(self.cache.prepare(self.source,title=title,artist='Fixture'))
            except BaseException as error:results.put(error)
        with mock.patch.object(rockbox_media,'_strip_embedded_pictures',side_effect=transform):
            for title in ('First','Second'):
                thread=Thread(target=work,args=(title,));self.threads.append(thread);thread.start()
            for thread in self.threads:thread.join(4);self.assertFalse(thread.is_alive())
        prepared=[results.get(timeout=1) for _ in range(2)]
        for item in prepared:self.assertNotIsInstance(item,BaseException)
        self.assertNotEqual(prepared[0].payload,prepared[1].payload)
        for item in prepared:self.cache.discard(item)
        self.assertEqual(self.source.read_bytes(),self.before)

    def test_cold_receipt_planning_cannot_discard_an_active_target_payload(self):
        planned=self.cache.plan(self.source,title='Shared',artist='Fixture')
        prepared=self.cache.materialize(planned)
        self.cache._receipt_path(self.source,'Shared','Fixture').unlink()
        again=self.other.plan(self.source,title='Shared',artist='Fixture')
        self.assertEqual(again.payload_sha256,planned.payload_sha256)
        self.assertTrue(prepared.payload.is_file())
        self.cache.discard(prepared)
        self.assertFalse(prepared.payload.exists())

    def test_foreign_same_byte_payload_replacement_survives_final_release(self):
        first=self.cache.prepare(self.source);second=self.other.prepare(self.source)
        replacement=first.payload.with_suffix('.foreign');replacement.write_bytes(first.payload.read_bytes())
        replacement.replace(first.payload);inode=first.payload.stat().st_ino
        self.cache.discard(first)
        with self.assertRaises(RuntimeError):self.other.discard(second)
        self.assertEqual(first.payload.stat().st_ino,inode)
        self.assertEqual(self.source.read_bytes(),self.before)

    def test_clear_preserves_unknown_profile_contents(self):
        profile=self.cache.root/rockbox_media.MEDIA_PROFILE;foreign=profile/'foreign'/'unowned'
        foreign.parent.mkdir(parents=True);foreign.write_bytes(b'foreign staging occupant')
        self.cache.clear()
        self.assertEqual(foreign.read_bytes(),b'foreign staging occupant')

    def test_metadata_repair_never_adopts_same_byte_payload_swapped_during_publication(self):
        from soundbox import stock_delete
        prepared = self.cache.prepare(self.source, title='Shared', artist='Fixture')
        owner = prepared._lease.entry
        proofs = owner.entities
        metadata = prepared.payload.parent / 'manifest.json'
        metadata.write_bytes(b'[]')
        original_metadata = metadata.read_bytes()
        payload = prepared.payload.read_bytes()
        foreign_identity = []
        move = stock_delete._exclusive_move

        def replace_payload(parent, name, destination, destination_name):
            move(parent, name, destination, destination_name)
            if (name.startswith('.repair-') and '.' not in name[1:]
                    and destination_name == 'manifest.json'):
                foreign = prepared.payload.with_suffix('.foreign')
                foreign.write_bytes(payload)
                foreign.replace(prepared.payload)
                foreign_identity.append(prepared.payload.stat().st_ino)

        with mock.patch.object(stock_delete, '_exclusive_move', side_effect=replace_payload):
            with self.assertRaises(RuntimeError):
                self.other.prepare(self.source, title='Shared', artist='Fixture')
        self.assertEqual(len(foreign_identity), 1)
        self.assertEqual(owner.entities, proofs)
        self.assertEqual((prepared.payload.read_bytes(), prepared.payload.stat().st_ino),
                         (payload, foreign_identity[0]))
        self.assertEqual(metadata.read_bytes(), original_metadata)
        with self.assertRaises(RuntimeError):
            self.cache.discard(prepared)
        self.assertEqual((prepared.payload.read_bytes(), prepared.payload.stat().st_ino),
                         (payload, foreign_identity[0]))
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_metadata_repair_never_adopts_same_byte_foreign_new_metadata(self):
        from soundbox import stock_delete
        prepared = self.cache.prepare(self.source, title='Shared', artist='Fixture')
        owner = prepared._lease.entry
        proofs = owner.entities
        metadata = prepared.payload.parent / 'manifest.json'
        metadata.write_bytes(b'[]')
        payload = prepared.payload.read_bytes()
        foreign = []
        move = stock_delete._exclusive_move

        def replace_metadata(parent, name, destination, destination_name):
            move(parent, name, destination, destination_name)
            if (name.startswith('.repair-') and '.' not in name[1:]
                    and destination_name == 'manifest.json'):
                replacement = metadata.with_suffix('.foreign')
                replacement.write_bytes(metadata.read_bytes())
                replacement.replace(metadata)
                foreign.append((metadata.read_bytes(), metadata.stat().st_ino))

        with mock.patch.object(stock_delete, '_exclusive_move', side_effect=replace_metadata):
            with self.assertRaises(RuntimeError):
                self.other.prepare(self.source, title='Shared', artist='Fixture')
        self.assertEqual(len(foreign), 1)
        self.assertEqual(owner.entities, proofs)
        self.assertEqual((metadata.read_bytes(), metadata.stat().st_ino), foreign[0])
        self.assertEqual(prepared.payload.read_bytes(), payload)
        with self.assertRaises(RuntimeError):
            self.cache.discard(prepared)
        self.assertEqual((metadata.read_bytes(), metadata.stat().st_ino), foreign[0])
        self.assertEqual(prepared.payload.read_bytes(), payload)
        self.assertEqual(self.source.read_bytes(), self.before)

    def test_foreign_metadata_replacement_refuses_before_retiring_owned_payload(self):
        prepared=self.cache.prepare(self.source,title='Shared',artist='Fixture')
        metadata=prepared.payload.parent/'manifest.json'
        replacement=metadata.with_suffix('.foreign');replacement.write_bytes(metadata.read_bytes())
        replacement.replace(metadata);identity=metadata.stat().st_ino
        payload=prepared.payload.read_bytes();foreign=metadata.read_bytes()
        with self.assertRaises(RuntimeError):self.cache.discard(prepared)
        self.assertEqual(prepared.payload.read_bytes(),payload)
        self.assertEqual((metadata.read_bytes(),metadata.stat().st_ino),(foreign,identity))
        with self.assertRaises(RuntimeError):self.cache.clear()
        self.assertEqual(prepared.payload.read_bytes(),payload)
        self.assertEqual(metadata.stat().st_ino,identity)

    def test_cache_root_replacement_after_prepare_cannot_repin_foreign_custody(self):
        prepared=self.cache.prepare(self.source,title='Shared',artist='Fixture')
        relative=prepared.payload.relative_to(self.cache.root)
        payload=prepared.payload.read_bytes();held=self.root/'held-cache'
        self.cache.root.rename(held)
        foreign=self.cache.root/relative;foreign.parent.mkdir(parents=True)
        foreign.write_bytes(payload);identity=foreign.stat().st_ino
        with self.assertRaises(RuntimeError):self.cache.discard(prepared)
        self.assertEqual((foreign.read_bytes(),foreign.stat().st_ino),(payload,identity))
        self.assertEqual((held/relative).read_bytes(),payload)
        foreign_root=self.root/'foreign-cache'
        self.cache.root.rename(foreign_root);held.rename(self.cache.root)
        self.cache.clear()
        self.assertFalse(prepared.payload.exists())
        self.assertEqual(((foreign_root/relative).read_bytes(),(foreign_root/relative).stat().st_ino),
                         (payload,identity))
        self.assertEqual(self.source.read_bytes(),self.before)

    def test_namespace_alias_during_claim_never_moves_or_unlinks_cache_entities(self):
        from soundbox import stock_delete
        retire=stock_delete.retire
        move=stock_delete._exclusive_move
        for level in ('entry','profile','root','ancestor'):
            with self.subTest(level=level):
                prepared=self.cache.prepare(self.source,title=level,artist='Fixture')
                payload=prepared.payload.read_bytes()
                metadata=prepared.payload.parent/'manifest.json';manifest=metadata.read_bytes()
                original={'entry':prepared.payload.parent,'profile':prepared.payload.parent.parent,
                          'root':self.cache.root,'ancestor':self.root}[level]
                moved=original.with_name(original.name+'-held')
                changed=[]
                def alias(session,entity,claim,**kwargs):
                    original.rename(moved);original.symlink_to(moved,target_is_directory=True)
                    changed.append(True)
                    return retire(session,entity,claim,**kwargs)
                try:
                    with mock.patch.object(stock_delete,'retire',side_effect=alias), \
                            mock.patch.object(stock_delete,'_exclusive_move',wraps=move) as claim:
                        with self.assertRaises((OSError,RuntimeError)):self.cache.discard(prepared)
                        claim.assert_not_called()
                    self.assertEqual(changed,[True])
                    self.assertEqual(prepared.payload.read_bytes(),payload)
                    self.assertEqual(metadata.read_bytes(),manifest)
                    self.assertEqual(self.source.read_bytes(),self.before)
                finally:
                    if original.is_symlink():original.unlink();moved.rename(original)
                self.cache.clear()
                self.assertFalse(prepared.payload.exists())


class SharedIpodArtworkServices(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        area=self.enterContext(tempfile.TemporaryDirectory());self.root=Path(area).resolve()
        self.images=[]
        for name,color in (('first','red'),('second','blue')):
            path=self.root/(name+'.jpg');Image.new('RGB',(32,32),color).save(path);self.images.append(path)

    def parallel(self,callables):
        results=Queue();barrier=Barrier(len(callables));threads=[]
        def run(call):
            try:barrier.wait(3);results.put(call())
            except BaseException as error:results.put(error)
        for call in callables:
            thread=Thread(target=run,args=(call,));threads.append(thread);thread.start()
        for thread in threads:thread.join(4);self.assertFalse(thread.is_alive())
        values=[results.get(timeout=1) for _ in threads]
        for value in values:self.assertNotIsInstance(value,BaseException)
        return values

    def test_stock_artwork_stale_instances_merge_source_hints(self):
        from soundbox.stock_artwork import StockArtworkCache
        first=StockArtworkCache(self.root/'stock');second=StockArtworkCache(first.root)
        first.prepare(self.images[0],save_index=False);second.prepare(self.images[1],save_index=False)
        self.parallel([first.flush_source_index,second.flush_source_index])
        cold=StockArtworkCache(first.root)
        self.assertEqual(set(cold._source_index),{str(path) for path in self.images})
        with mock.patch.object(StockArtworkCache,'_capture_source',side_effect=AssertionError('Merged warm hint lost')):
            for image in self.images:cold.prepare(image)

    def test_stock_identical_pixels_encode_once_across_cache_instances(self):
        from soundbox.stock_artwork import StockArtworkCache
        from clickwheel.ipod.artworkdb_writer import rgb565
        first=StockArtworkCache(self.root/'stock');second=StockArtworkCache(first.root)
        convert=rgb565.convert_art_for_ipod
        with mock.patch.object(rgb565,'convert_art_for_ipod',wraps=convert) as encode:
            values=self.parallel([lambda:first.prepare(self.images[0]),lambda:second.prepare(self.images[0])])
        self.assertEqual(encode.call_count,len(first.formats))
        self.assertEqual(values[0],values[1])

    def test_rockbox_artwork_merges_hints_and_encodes_same_content_once(self):
        from soundbox.rockbox_media import RockboxArtworkCache
        first=RockboxArtworkCache(self.root/'art');second=RockboxArtworkCache(first.root)
        encode=rockbox_media.artencode.to_rockbox_cover
        with mock.patch.object(rockbox_media.artencode,'to_rockbox_cover',wraps=encode) as render:
            self.parallel([lambda:first.prepare(self.images[0]),lambda:second.prepare(self.images[0])])
        self.assertEqual(render.call_count,1)
        second.prepare(self.images[1])
        self.parallel([first.flush_source_index,second.flush_source_index])
        self.assertEqual(set(RockboxArtworkCache(first.root)._source_index),{str(path) for path in self.images})

    def test_preparation_inventories_merge_and_stale_prune_preserves_newer_receipt(self):
        from soundbox.preparation_inventory import PreparationInventory
        path=self.root/'preparation.json';initial=PreparationInventory(path)
        initial.remember('shared','old','old');initial.flush()
        first=PreparationInventory(path);second=PreparationInventory(path)
        first.remember('first','one','one');second.remember('second','two','two')
        self.parallel([first.flush,second.flush])
        self.assertTrue(PreparationInventory(path).matches('first','one'))
        self.assertTrue(PreparationInventory(path).matches('second','two'))
        stale=PreparationInventory(path);newer=PreparationInventory(path)
        stale.forget('shared');newer.remember('shared','new','new');newer.flush();stale.flush()
        self.assertTrue(PreparationInventory(path).matches('shared','new'))

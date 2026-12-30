"""Explicit partial Cancel exercises actual generated catalogs and publication."""
import unittest
from unittest import mock

from soundbox import cdj_transaction as tx
from soundbox.cdj_partial_export import PartialExportCommitted
from soundbox.cdj_usb import read_library
from soundbox.operation_control import (CancellationEvent, CancellationReason,
    OperationCancelled, operation_scope, request_cancel)
from tests import test_cdj_integration as fixtures


class PartialCdjExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.case = case = fixtures.CdjIntegrationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.extra_track('18')
        case.playlist.keys=['17','18','17']

    def cancel_after_ready(self, plan, *, reason=CancellationReason.USER_CANCEL, first_id='17', destination_failed=lambda:False):
        event=CancellationEvent()
        # Audio and its analysis/artwork must all finish before a song qualifies.
        from soundbox.cdj_incremental import referenced_files
        first=next(row for row in plan.manifest['view']['track_rows'] if str(row['source_id'])==first_id)
        wanted=referenced_files({'track_rows':[first]})
        changed={change.path for change in plan.changes}
        seen=set(plan.manifest['files'])-changed
        def completed(_done,_total,path):
            seen.add(path)
            if wanted<=seen:request_cancel(event,reason)
        with operation_scope(event), mock.patch('soundbox.cdj_source.capture_metadata',
                side_effect=AssertionError('Partial finalization reread source metadata')):
            with self.assertRaises(OperationCancelled) as caught:
                tx.commit(plan, on_progress=completed, destination_failed=destination_failed)
        return caught.exception

    def partially_copied_playlist(self):
        from soundbox.library import Playlist
        case = self.case
        selection = Playlist('Partial', [], ['23', '24', '25'], pid='partial')
        for key in selection.keys:
            case.extra_track(key)
        case.lib.playlists.append(selection)
        plan = case.selected([selection])
        result = self.cancel_after_ready(plan, first_id='23')
        self.assertIsInstance(result, PartialExportCommitted)
        self.assertEqual((result.saved, result.total), (1, 3))
        audio = {name for name in plan.manifest['files'] if name.startswith('Contents/')}
        self.assertEqual(len(audio), 3)
        self.assertTrue(all((case.target / name).is_file() for name in audio))
        pending = audio - result.manifest['files'].keys()
        self.assertEqual(len(pending), 2)
        return selection, audio, pending

    def test_resume_reuses_all_copied_audio_with_ownership_through_delete(self):
        from soundbox.cdj_export import plan_playlist_delete
        case = self.case
        selection, audio, _ = self.partially_copied_playlist()
        before = {name: (case.target / name).stat().st_ino for name in audio}
        resumed = case.selected([selection])
        self.assertFalse(any(c.path in audio for c in resumed.changes))
        self.assertTrue(all(resumed.manifest['files'][name]['owned'] for name in audio))
        tx.commit(resumed)
        self.assertEqual(before, {name: (case.target / name).stat().st_ino for name in audio})
        current = read_library(case.target, case.token, check_pair=True)
        self.assertEqual(len(current.songs), 3)
        delete = plan_playlist_delete(case.target, [p.id for p in current.playlists],
            token=case.token, volume_uuid=case.volume, recovery_root=case.recovery,
            expected_catalog_files=current.files)
        self.addCleanup(delete.close)
        tx.commit(delete)
        self.assertFalse(any((case.target / name).exists() for name in audio))

    def test_resume_checks_unpublished_audio_even_after_partial_ack(self):
        import os
        case = self.case
        selection, _, pending = self.partially_copied_playlist()
        path = case.target / next(iter(pending))
        original = path.stat()
        with path.open('r+b') as output:
            output.write(b'foreign')
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, 'Unowned CDJ file conflicts'):
            case.selected([selection])
        with path.open('rb') as source:
            self.assertEqual(source.read(7), b'foreign')

    def test_partial_reuse_needs_original_local_proof_ack_and_exact_successor(self):
        import json
        case = self.case
        selection, _, pending = self.partially_copied_playlist()
        session = tx.CdjSession(case.target, [], token=case.token, volume_uuid=case.volume)
        self.assertTrue(pending <= tx.reusable_proof(session, case.recovery)['files'].keys())
        for pattern in ('*.reusable.json', '*.partial.ack.json'):
            path, = case.recovery.rglob(pattern)
            held = path.with_suffix('.held')
            path.rename(held)
            self.assertEqual(tx.reusable_proof(session, case.recovery), {})
            held.rename(path)
        manifest = case.target / tx.MANIFEST
        current = json.loads(manifest.read_bytes())
        manifest.write_bytes(tx._json(dict(current, selection=[])))
        self.assertEqual(tx.reusable_proof(session, case.recovery), {})
        manifest.write_bytes(tx._json(dict(current, generation='a'*32)))
        self.assertEqual(tx.reusable_proof(session, case.recovery), {})
        resumed = case.selected([selection])
        self.assertFalse(any(resumed.manifest['files'][name]['owned'] for name in pending))

    def test_fresh_cancel_keeps_completed_song_and_source_occurrences(self):
        case=self.case
        plan=case.selected([case.playlist])
        result=self.cancel_after_ready(plan)
        self.assertIsInstance(result,PartialExportCommitted)
        self.assertEqual((result.saved,result.total),(1,2))
        native=read_library(case.target,case.token,check_pair=True)
        self.assertEqual([song.source_id for song in native.songs],['17'])
        playlist=next(row for row in native.playlists if not row.folder)
        self.assertEqual(len(playlist.entries),2)
        self.assertEqual(case.playlist.keys,['17','18','17'])
        self.assertEqual(len(list(case.recovery.rglob('*.partial.json'))),1)

    def test_zero_usable_cancel_preserves_previous_generation(self):
        case=self.case
        case.playlist.keys=['17']
        tx.commit(case.selected([case.playlist]))
        before={path:path.read_bytes() for path in (case.target/'PIONEER/rekordbox').iterdir() if path.is_file()}
        case.playlist.keys=['18']
        plan=case.selected([case.playlist])
        event=CancellationEvent();request_cancel(event,CancellationReason.USER_CANCEL)
        with operation_scope(event), self.assertRaises(OperationCancelled) as caught:
            tx.commit(plan)
        self.assertNotIsInstance(caught.exception,PartialExportCommitted)
        for path,raw in before.items():self.assertEqual(path.read_bytes(),raw)

    def test_disconnection_never_finalizes_partial(self):
        case=self.case
        result=self.cancel_after_ready(case.selected([case.playlist]),reason=CancellationReason.DISCONNECTED)
        self.assertNotIsInstance(result,PartialExportCommitted)
        self.assertFalse((case.target/tx.MANIFEST).exists())

    def test_replacement_cancel_keeps_shared_song_in_other_playlist(self):
        from soundbox.library import Playlist
        case=self.case
        shared=Playlist('Other',[],keys=['18'],pid='other')
        case.lib.playlists.append(shared)
        case.playlist.keys=['18']
        tx.commit(case.selected([case.playlist,shared]))
        case.playlist.keys=['17','18','17']
        plan=case.selected([case.playlist])
        result=self.cancel_after_ready(plan)
        self.assertIsInstance(result,PartialExportCommitted)
        native=read_library(case.target,case.token,check_pair=True)
        other=next(row for row in native.playlists if row.title=='Other')
        self.assertEqual(len(other.entries),1)
        self.assertEqual({song.source_id for song in native.songs},{'17','18'})

    def test_addition_failure_during_partial_asset_readback(self):
        self._interrupt_partial('asset')

    def test_addition_failure_during_partial_publication(self):
        self._interrupt_partial('publication')

    def test_addition_failure_during_partial_catalog_readback(self):
        self._interrupt_partial('catalog')

    def _interrupt_partial(self, stage):
        from threading import Event

        plan = self.case.selected([self.case.playlist])
        failed = Event()
        verify = tx._verify_published
        copy = tx.CdjSession.atomic_copy

        def readback(session, relative, expected):
            result = verify(session, relative, expected)
            if stage == 'catalog' and relative == tx.DATABASE_FILES[-1]:
                failed.set()
            if stage == 'asset' and relative.startswith('Contents/'):
                failed.set()
            return result

        def publish(session, source, destination, **kwargs):
            result = copy(session, source, destination, **kwargs)
            if stage == 'publication' and destination == self.case.target / tx.DATABASE_FILES[0]:
                failed.set()
            return result

        with (
            mock.patch.object(tx, '_verify_published', side_effect=readback),
            mock.patch.object(tx.CdjSession, 'atomic_copy', publish),
            mock.patch.object(tx, 'recover', wraps=tx.recover) as recovery,
        ):
            result = self.cancel_after_ready(plan, destination_failed=failed.is_set)
        self.assertTrue(failed.is_set())
        self.assertNotIsInstance(result, PartialExportCommitted)
        # Only the initial Cancel may recover, before narrowing the selection.
        self.assertEqual(recovery.call_count, 1)
        self.assertFalse((self.case.target / tx.MANIFEST).exists())
        if stage == 'asset':
            # Reused audio is checked before the partial transaction starts.
            self.assertFalse((self.case.target / tx.JOURNAL).exists())
            self.assertTrue((self.case.target / '.soundbox-cdj/reusable.json').is_file())
        else:
            self.assertEqual(result.recovery_status, 'recovery required')
            self.assertTrue((self.case.target / tx.JOURNAL).is_file())

    def test_partial_manifest_failure_restores_previous_catalogs(self):
        case=self.case
        plan=case.selected([case.playlist])
        write=tx.CdjSession.atomic_write
        def fail_manifest(session,path,raw):
            if path==case.target/tx.MANIFEST:
                raise OSError('Generated partial manifest failure')
            return write(session,path,raw)
        with mock.patch.object(tx.CdjSession,'atomic_write',fail_manifest), \
                self.assertRaisesRegex(OSError,'partial manifest failure'):
            self.cancel_after_ready(plan)
        self.assertFalse((case.target/tx.MANIFEST).exists())
        self.assertFalse((case.target/tx.JOURNAL).exists())
        self.assertEqual(case.playlist.keys,['17','18','17'])

    def test_new_stale_reason_during_narrowing_refuses_partial_publication(self):
        from soundbox import cdj_partial_export
        case=self.case
        plan=case.selected([case.playlist])
        merge=cdj_partial_export._merge
        def lose_owner(*args,**kwargs):
            result=merge(*args,**kwargs)
            # Simulate source/mount owner invalidation after explicit Cancel.
            # Narrowing runs with cooperative cancellation disabled; its explicit
            # current callback still sees the original typed event below.
            event.request(CancellationReason.STALE)
            return result
        from soundbox.cdj_incremental import referenced_files
        first=next(row for row in plan.manifest['view']['track_rows'] if str(row['source_id'])=='17')
        wanted=referenced_files({'track_rows':[first]})
        event=CancellationEvent();seen=set(plan.manifest['files'])-{c.path for c in plan.changes}
        def completed(_done,_total,path):
            seen.add(path)
            if wanted<=seen:event.request(CancellationReason.USER_CANCEL)
        with operation_scope(event),mock.patch.object(cdj_partial_export,'_merge',side_effect=lose_owner), \
                self.assertRaises(OperationCancelled) as caught:
            tx.commit(plan,on_progress=completed)
        self.assertNotIsInstance(caught.exception,PartialExportCommitted)
        self.assertFalse((case.target/tx.MANIFEST).exists())

    def test_normal_commit_reads_each_destination_catalog_once_without_audio_pass(self):
        from tests import test_cdj_transaction as transaction_fixtures
        case=transaction_fixtures.CdjTransactionTests();case.setUp();self.addCleanup(case.doCleanups)
        verify=tx._verify_published;read=[]
        def checked(session,path,expected):
            read.append(path)
            return verify(session,path,expected)
        with mock.patch.object(tx,'_verify_published',side_effect=checked):
            tx.commit(case.plan())
        from soundbox.cdj_usb import DATABASE_FILES
        self.assertEqual(read,list(DATABASE_FILES))

    def test_corrupt_destination_catalog_refuses_manifest_and_preserves_recovery(self):
        from tests import test_cdj_transaction as transaction_fixtures
        from soundbox.cdj_usb import DATABASE_FILES
        case=transaction_fixtures.CdjTransactionTests();case.setUp();self.addCleanup(case.doCleanups)
        copy=tx.CdjSession.atomic_copy
        def corrupt(session,source,destination,**kwargs):
            result=copy(session,source,destination,**kwargs)
            if destination==case.target/DATABASE_FILES[0]:
                raw=destination.read_bytes();destination.write_bytes(bytes([raw[0]^1])+raw[1:])
            return result
        with mock.patch.object(tx.CdjSession,'atomic_copy',corrupt),self.assertRaises(ValueError):
            tx.commit(case.plan())
        self.assertFalse((case.target/tx.MANIFEST).exists())
        self.assertTrue((case.target/tx.JOURNAL).is_file())

    def test_partial_commit_verifies_actual_media_before_catalog_publication(self):
        case=self.case;plan=case.selected([case.playlist]);checked=[]
        verify=tx._verify_published
        def observed(session,path,expected):
            checked.append(path)
            if path.startswith('Contents/'):
                self.assertFalse((case.target/tx.MANIFEST).exists())
            return verify(session,path,expected)
        with mock.patch.object(tx,'_verify_published',side_effect=observed):
            result=self.cancel_after_ready(plan)
        self.assertIsInstance(result,PartialExportCommitted)
        self.assertTrue(any(path.startswith('Contents/') for path in checked))

    def test_foreign_preexisting_partial_receipt_is_never_overwritten(self):
        from soundbox import cdj_partial_export as partial
        plan=self.case.selected([self.case.playlist]);create=partial._create_private_receipt;foreign=[]
        def occupy(session,path,row):
            if row.get('kind')=='cdj-partial-export':
                path.write_bytes(b'foreign preexisting partial intention')
                foreign.append(path)
            return create(session,path,row)
        with mock.patch.object(partial,'_create_private_receipt',side_effect=occupy), \
                self.assertRaises(FileExistsError):
            self.cancel_after_ready(plan)
        self.assertEqual(len(foreign),1)
        self.assertEqual(foreign[0].read_bytes(),b'foreign preexisting partial intention')
        self.assertFalse((self.case.target/tx.MANIFEST).exists())

    def test_same_byte_receipt_swap_before_ack_preserves_foreign_entity_and_saved_catalog(self):
        from soundbox import cdj_partial_export as partial
        from soundbox.operation_control import CommittedOperationError
        plan=self.case.selected([self.case.playlist]);ack=partial._acknowledge_private_receipt;foreign=[]
        def swap(session,entity,row,generation):
            path=entity.relative_path;replacement=path.with_suffix('.foreign')
            replacement.write_bytes(path.read_bytes());replacement.replace(path)
            foreign.append((path,path.stat().st_ino))
            return ack(session,entity,row,generation)
        with mock.patch.object(partial,'_acknowledge_private_receipt',side_effect=swap), \
                self.assertRaises(CommittedOperationError) as caught:
            self.cancel_after_ready(plan)
        self.assertTrue(caught.exception.committed)
        self.assertEqual(len(foreign),1)
        path,inode=foreign[0];self.assertEqual(path.stat().st_ino,inode)
        self.assertFalse(path.with_suffix('.ack.json').exists())
        native=read_library(self.case.target,self.case.token,check_pair=True)
        self.assertEqual([song.source_id for song in native.songs],['17'])

    def test_foreign_acknowledgement_is_never_replaced(self):
        from soundbox import cdj_partial_export as partial
        from soundbox.operation_control import CommittedOperationError
        plan=self.case.selected([self.case.playlist]);ack=partial._acknowledge_private_receipt;foreign=[]
        def occupy(session,entity,row,generation):
            path=entity.relative_path.with_suffix('.ack.json');path.write_bytes(b'foreign acknowledgement')
            foreign.append(path)
            return ack(session,entity,row,generation)
        with mock.patch.object(partial,'_acknowledge_private_receipt',side_effect=occupy), \
                self.assertRaises(CommittedOperationError):
            self.cancel_after_ready(plan)
        self.assertEqual(foreign[0].read_bytes(),b'foreign acknowledgement')
        native=read_library(self.case.target,self.case.token,check_pair=True)
        self.assertEqual([song.source_id for song in native.songs],['17'])

    def test_private_receipt_symlink_cannot_open_or_replace_foreign_target(self):
        from soundbox import cdj_partial_export as partial
        from soundbox.sync import DeviceSession
        root=self.case.root/'private-receipts';root.mkdir()
        foreign=self.case.root/'foreign.json';foreign.write_bytes(b'preserve foreign bytes')
        path=root/'selected.partial.json';path.symlink_to(foreign)
        session=DeviceSession(root,[],create=False)
        with self.assertRaises((OSError,RuntimeError,ValueError)):
            partial._create_private_receipt(session,path,dict(kind='cdj-partial-export',schema=1))
        self.assertTrue(path.is_symlink());self.assertEqual(foreign.read_bytes(),b'preserve foreign bytes')

    def test_private_ack_refuses_replaced_parent_without_touching_foreign_ack(self):
        from soundbox import cdj_partial_export as partial
        from soundbox.sync import DeviceSession
        root=self.case.root/'private-receipts';root.mkdir();parent=root/'volume';parent.mkdir()
        path=parent/'selected.partial.json';row=dict(kind='cdj-partial-export',schema=1,volume_uuid='fixture')
        session=DeviceSession(root,[],create=False);entity=partial._create_private_receipt(session,path,row)
        parent.rename(root/'original-volume');foreign=self.case.root/'foreign-volume';foreign.mkdir()
        ack=foreign/path.with_suffix('.ack.json').name;ack.write_bytes(b'foreign acknowledgement')
        parent.symlink_to(foreign,target_is_directory=True)
        with self.assertRaises((OSError,RuntimeError,ValueError)):
            partial._acknowledge_private_receipt(session,entity,row,'generated-generation')
        self.assertEqual(ack.read_bytes(),b'foreign acknowledgement')
        self.assertTrue(parent.is_symlink())

"""Completed device payload retirement uses generated private directories only."""
import hashlib
import json
import os
import struct
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from soundbox import stock_delete
from soundbox.sync import DeviceSession
from soundbox import transaction_outcome as outcome


class PlaylistObservations(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cache = root / 'cache'
        self.target = root / 'USB'
        self.target.mkdir()
        self.recovery = Path('rockbox-playlists-' + hashlib.sha256(b'volume and predecessor').hexdigest())
        self.session = DeviceSession(self.target, [], create=False)
        self.legacy = {'/Playlists/A.m3u8': ['A', 'old', 8, 'digest']}
        outcome.record_outcome(self.session, self.recovery, 'recovery required',
                               local_only=True, local_root=self.cache, published_playlists=self.legacy)

    def lookup(self, target):
        return outcome.interrupted_observations(self.cache, target, self.recovery, playlist_volume_uuid='A')

    def test_legacy_receipt_requires_original_path_and_recovery(self):
        self.assertEqual(self.lookup(self.target)['published_playlists'], self.legacy)
        self.assertEqual(self.lookup(self.target.with_name('USB 1')), {})
        self.assertEqual(outcome.interrupted_observations(self.cache, self.target, Path('other'),
                                                         playlist_volume_uuid='A'), {})

    def test_invalid_uuid_receipt_cannot_fall_back_to_valid_legacy_receipt(self):
        import errno
        current = {'/Playlists/A.m3u8': ['A', 'current', 8, 'digest']}
        outcome.record_outcome(self.session, self.recovery, 'recovery required', local_only=True,
                               local_root=self.cache, published_playlists=current, playlist_volume_uuid='A')
        self.assertEqual(self.lookup(self.target)['published_playlists'], current)
        path = outcome._outcome_path(self.cache, self.target, self.recovery, playlist_volume_uuid='A')
        row = json.loads(path.read_bytes())
        for data in (b'{', json.dumps(dict(row, playlist_volume_uuid='B')).encode(),
                     json.dumps(dict(row, recovery='other')).encode(), json.dumps(dict(row, published_playlists=[])).encode()):
            with self.subTest(data=data):
                path.write_bytes(data)
                self.assertEqual(self.lookup(self.target), {})

        path.write_bytes(json.dumps(row).encode())
        real_open = os.open
        for code in (errno.EACCES, errno.EIO):
            def fail_current(candidate, *args, **kwargs):
                if candidate == path:
                    raise OSError(code, 'receipt unavailable')
                return real_open(candidate, *args, **kwargs)

            with self.subTest(code=code), mock.patch.object(os, 'open', fail_current):
                self.assertEqual(self.lookup(self.target), {})

    def test_non_playlist_recovery_cannot_change_scope(self):
        with self.assertRaises(ValueError):
            outcome.record_outcome(self.session, self.recovery, 'recovery required', local_only=True,
                                   local_root=self.cache, playlist_volume_uuid='A',
                                   verified_files=(('a', 1, 'digest'),))
        with self.assertRaises(ValueError):
            outcome.record_outcome(self.session, self.recovery, 'recovery required', local_only=True,
                                   local_root=self.cache, playlist_volume_uuid='A', published_playlists=self.legacy,
                                   verified_files=(('a', 1, 'digest'),))


class RecoveryPayloadRetirement(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.session=DeviceSession(self.root,[],create=False)
        self.directory=Path('.soundbox/stock-ipod-recovery/generated-private-transaction')
        self.evidence=outcome.begin_recovery(self.session,self.directory)
        self.session.atomic_write(self.directory/'plan.json',b'{"transaction_state":"executing"}\n')
        self.paths=[self.directory/'iTunesDB.before',self.directory/'media/original.before']
        for index,path in enumerate(self.paths):self.session.atomic_write(path,bytes([index+1])*65536)
        self.evidence=self.evidence.remember(self.session,self.paths)

    def complete(self,state='committed'):
        outcome.record_outcome(self.session,self.directory,state)

    def test_remount_without_retirement_preserves_committed_evidence(self):
        self.complete()
        index = self.root / self.directory.parent / 'pending-retirement.json'
        journal = self.root / self.directory / 'plan.json'
        pending = json.loads(index.read_bytes())
        plan = json.loads(journal.read_bytes())
        pending['directories'][self.directory.name][0] += 1
        plan['mount_identity'][0] += 1
        index.write_text(json.dumps(pending))
        journal.write_text(json.dumps(plan))
        paths = [index, journal, *(self.root / path for path in self.paths)]
        before = [path.read_bytes() for path in paths]
        resume = outcome.resume_completed_payload_retirement
        self.assertEqual(resume(self.session, 'stock-ipod-recovery'), ())
        self.assertEqual([path.read_bytes() for path in paths], before)
        plan['payload_retirement'] = dict(format=outcome._RETIREMENT, complete=True)
        journal.write_text(json.dumps(plan))
        self.assertTrue(resume(self.session, 'stock-ipod-recovery'))
        self.assertEqual(index.read_bytes(), before[0])
        self.assertTrue(all(path.exists() for path in paths))

    def seal_retirement(self, *, files=None, directories=None):
        self.complete()
        plan=json.loads((self.root/self.directory/'plan.json').read_bytes())
        plan['payload_retirement']={
            'format':outcome._RETIREMENT,'complete':False,
            'mount_identity':self.evidence.mount_identity,
            'directory_identity':self.evidence.directory_identity,
            'files':([dict(path=str(item.relative_path),epoch=item.epoch,parent=item.parent_identity)
                      for item in self.evidence.files] if files is None else files),
            'directories':([dict(path=str(path),identity=identity)
                            for path,identity in self.evidence.directories] if directories is None else directories),
        }
        self.session.atomic_write(self.directory/'plan.json',json.dumps(plan).encode())
        return plan['payload_retirement']

    def test_resumed_traversal_refuses_all_disposal_before_descriptor_guard_is_needed(self):
        outside=Path('foreign-original.wav');original=self.root/outside
        original.write_bytes(b'unrelated device audio remains exact')
        traversal=self.directory/'../../../foreign-original.wav'
        self.assertTrue(traversal.is_relative_to(self.directory))  # Insufficient old guard.
        # Descriptor publication already refuses traversal independently. The
        # complete resumed record must fail before earlier valid rows retire.
        with self.assertRaisesRegex(RuntimeError,'Invalid device publication path'):
            stock_delete.capture(self.session,traversal)
        captured=stock_delete.capture(self.session,outside)
        row=self.seal_retirement()
        row['files'].append(dict(path=str(traversal),epoch=captured.epoch,parent=captured.parent_identity))
        self.seal_retirement(files=row['files'])
        before=original.read_bytes();identity=stock_delete.capture(self.session,outside)
        with mock.patch.object(stock_delete,'retire',wraps=stock_delete.retire) as retirement:
            warnings=outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery')
        self.assertEqual(len(warnings),1);self.assertIn('private transaction child',warnings[0])
        retirement.assert_not_called()
        self.assertEqual(original.read_bytes(),before)
        self.assertEqual(stock_delete.capture(self.session,outside),identity)
        self.assertTrue(all((self.root/path).is_file() for path in self.paths))

    def test_resumed_file_and_directory_evidence_rejects_invalid_paths_before_disposal(self):
        row=self.seal_retirement()
        invalid=[self.directory/'../foreign',self.directory/'media/../../foreign',
                 self.root/'foreign',self.directory,self.directory/'media\\..\\foreign']
        for field in ('files','directories'):
            for path in invalid+([self.directory/'plan.json'] if field=='files' else []):
                changed=json.loads(json.dumps(row))
                changed[field].append(dict(path=str(path),**(
                    {'epoch':self.evidence.files[0].epoch,'parent':self.evidence.files[0].parent_identity}
                    if field=='files' else {'identity':self.evidence.directory_identity})))
                with self.subTest(field=field,path=path):
                    self.seal_retirement(files=changed['files'],directories=changed['directories'])
                    with mock.patch.object(stock_delete,'retire',wraps=stock_delete.retire) as retirement:
                        warnings=outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery')
                    self.assertEqual(len(warnings),1);retirement.assert_not_called()
                    self.assertTrue(all((self.root/item).is_file() for item in self.paths))

    def test_resumed_unknown_inventory_is_preserved_before_any_known_payload_disposal(self):
        self.seal_retirement();foreign=self.root/self.directory/'foreign-original'
        foreign.write_bytes(b'unknown contents')
        with mock.patch.object(stock_delete,'retire',wraps=stock_delete.retire) as retirement:
            warnings=outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery')
        self.assertEqual(len(warnings),1);self.assertIn('unknown',warnings[0])
        retirement.assert_not_called();self.assertEqual(foreign.read_bytes(),b'unknown contents')
        self.assertTrue(all((self.root/path).is_file() for path in self.paths))

    def test_resumed_stale_file_or_directory_identity_refuses_before_disposal(self):
        row=self.seal_retirement()
        cases=[]
        for field,cell in (('files','epoch'),('files','parent'),('directories','identity')):
            changed=json.loads(json.dumps(row));changed[field][0][cell][1]+=1;cases.append((field,cell,changed))
        malformed=json.loads(json.dumps(row));malformed['files'][0]['epoch']=[]
        cases.append(('files','malformed epoch',malformed))
        for field,cell,changed in cases:
            with self.subTest(field=field,cell=cell):
                self.seal_retirement(files=changed['files'],directories=changed['directories'])
                with mock.patch.object(stock_delete,'retire',wraps=stock_delete.retire) as retirement:
                    warnings=outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery')
                self.assertEqual(len(warnings),1);retirement.assert_not_called()
                self.assertTrue(all((self.root/path).is_file() for path in self.paths))

    def test_success_removes_payloads_without_reading_them_and_keeps_compact_receipt(self):
        self.complete();original_open=Path.open
        def opened(path,*args,**kwargs):
            if path in {self.root/path for path in self.paths}:raise AssertionError('Payload was read during cleanup')
            return original_open(path,*args,**kwargs)
        with (mock.patch.object(Path,'open',opened),
              mock.patch.object(hashlib,'file_digest',side_effect=AssertionError('No payload digest required'))):
            self.evidence.retire(self.session)
        self.assertEqual([path.relative_to(self.root/self.directory).as_posix()
                          for path in (self.root/self.directory).rglob('*')],['plan.json'])
        receipt=json.loads((self.root/self.directory/'plan.json').read_bytes())
        self.assertTrue(receipt['payload_retirement']['complete'])
        self.assertEqual(receipt['payload_retirement']['retired_bytes'],2*65536)
        self.assertLess((self.root/self.directory/'plan.json').stat().st_size,2048)

    def test_unfinished_and_unknown_or_replaced_entities_are_preserved(self):
        with self.assertRaisesRegex(RuntimeError,'Unfinished'):self.evidence.retire(self.session)
        self.complete();foreign=self.root/self.directory/'foreign-original'
        foreign.write_bytes(b'keep unrelated contents')
        with self.assertRaisesRegex(RuntimeError,'[Uu]nknown'):self.evidence.retire(self.session)
        self.assertEqual(foreign.read_bytes(),b'keep unrelated contents');foreign.unlink()
        path=self.root/self.paths[0];replacement=self.root/'replacement'
        replacement.write_bytes(path.read_bytes());replacement.replace(path)
        with self.assertRaises(stock_delete.IndexedDeleteError):self.evidence.retire(self.session)
        self.assertEqual(path.read_bytes(),b'\x01'*65536)
        self.assertTrue((self.root/self.paths[1]).exists())

    def test_foreign_leaf_arriving_during_claim_is_restored_and_never_disposed(self):
        self.complete();original=stock_delete._exclusive_move;changed=[]
        def replace(parent,name,holding,claim):
            if name=='iTunesDB.before' and not changed:
                changed.append(True);path=self.root/self.paths[0]
                replacement=self.root/'replacement';replacement.write_bytes(b'foreign replacement')
                replacement.replace(path)
            return original(parent,name,holding,claim)
        with mock.patch.object(stock_delete,'_exclusive_move',side_effect=replace):
            with self.assertRaises(stock_delete.IndexedDeleteError):self.evidence.retire(self.session)
        self.assertEqual((self.root/self.paths[0]).read_bytes(),b'foreign replacement')
        self.assertTrue((self.root/self.paths[1]).exists())

    def test_partial_cleanup_resumes_from_its_bound_metadata_without_payload_reads(self):
        self.complete();original=stock_delete.retire;calls=[]
        def interrupted(session,item,claim):
            calls.append(item.relative_path)
            if len(calls)==2:raise OSError('Generated cleanup interruption')
            return original(session,item,claim)
        with mock.patch.object(stock_delete,'retire',side_effect=interrupted):
            with self.assertRaisesRegex(OSError,'interruption'):self.evidence.retire(self.session)
        self.assertFalse((self.root/self.paths[0]).exists());self.assertTrue((self.root/self.paths[1]).exists())
        self.assertEqual(outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery'),())
        self.assertFalse((self.root/self.paths[1]).exists())
        self.assertTrue(json.loads((self.root/self.directory/'plan.json').read_bytes())['payload_retirement']['complete'])

    def test_crash_after_empty_directory_removal_resumes_without_recreating_claims(self):
        self.complete();original=DeviceSession.atomic_write
        def interrupted(session,destination,data):
            if Path(destination)==self.directory/'plan.json' and json.loads(data).get('payload_retirement',{}).get('complete') is True:
                raise SystemExit('Generated crash before final completion receipt')
            return original(session,destination,data)
        with mock.patch.object(DeviceSession,'atomic_write',interrupted):
            with self.assertRaises(SystemExit):self.evidence.retire(self.session)
        self.assertFalse((self.root/self.directory/'.retiring').exists())
        self.assertFalse(any((self.root/path).exists() for path in self.paths))
        self.assertEqual(outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery'),())
        self.assertTrue(json.loads((self.root/self.directory/'plan.json').read_bytes())['payload_retirement']['complete'])

    def test_only_captured_valid_private_appledouble_companions_are_retired(self):
        directory=self.directory.with_name('generated-os-companions')
        evidence=outcome.begin_recovery(self.session,directory)
        self.session.atomic_write(directory/'plan.json',b'{"transaction_state":"executing"}')
        payload=directory/'catalog/old.before';self.session.atomic_write(payload,b'previous catalog')
        companion=struct.pack('>II16sHIII',0x00051607,0x00020000,b'Mac OS X        ',1,9,38,32)+b'\0'*32
        for path in (directory/'._catalog',directory/'catalog/._old.before',directory/'._plan.json'):
            self.session.atomic_write(path,companion)
        evidence=evidence.remember(self.session,(payload,))
        outcome.record_outcome(self.session,directory,'committed');evidence.retire(self.session)
        self.assertEqual({path.relative_to(self.root/directory).as_posix() for path in (self.root/directory).rglob('*')},
                         {'plan.json','._plan.json'})
        self.complete();foreign=self.root/self.directory/'media/._original.before'
        foreign.write_bytes(b'foreign content with an OS-like filename')
        with self.assertRaisesRegex(RuntimeError,'unknown'):self.evidence.retire(self.session)
        self.assertEqual(foreign.read_bytes(),b'foreign content with an OS-like filename')

    def test_new_claim_directory_appledouble_is_captured_before_retirement(self):
        self.complete();original=os.mkdir
        companion=struct.pack('>II16sHIII',0x00051607,0x00020000,b'Mac OS X        ',1,9,38,32)+b'\0'*32
        def with_os_metadata(path,*args,**kwargs):
            result=original(path,*args,**kwargs)
            if path=='.retiring':
                (self.root/self.directory/'._.retiring').write_bytes(companion)
            return result
        with mock.patch.object(os,'mkdir',side_effect=with_os_metadata):self.evidence.retire(self.session)
        self.assertEqual({path.relative_to(self.root/self.directory).as_posix()
                          for path in (self.root/self.directory).rglob('*')},{'plan.json'})

    def test_rolled_back_payloads_retire_but_unproved_legacy_archives_do_not(self):
        self.complete('rolled back');self.evidence.retire(self.session)
        legacy=Path('.soundbox/stock-ipod-recovery/legacy-completed')
        self.session.atomic_write(legacy/'plan.json',b'{"transaction_state":"committed"}')
        self.session.atomic_write(legacy/'iTunesDB.before',b'preserve legacy unknown outer ownership')
        with mock.patch.object(outcome.os,'scandir',side_effect=AssertionError('No historical directory walk')):
            warnings=outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery')
        self.assertEqual(warnings,())
        self.assertEqual((self.root/legacy/'iTunesDB.before').read_bytes(),b'preserve legacy unknown outer ownership')

    def test_crash_after_claim_preserves_both_original_and_foreign_claims_with_honest_notice(self):
        self.complete();original=stock_delete._exclusive_move;claimed=[]
        def interrupted(parent,name,holding,claim):
            result=original(parent,name,holding,claim)
            if name=='iTunesDB.before':
                claimed.append(claim)
                raise SystemExit('Generated crash after claim')
            return result
        with mock.patch.object(stock_delete,'_exclusive_move',side_effect=interrupted):
            with self.assertRaises(SystemExit):self.evidence.retire(self.session)
        path=self.root/self.directory/'.retiring'/claimed[0]
        self.assertEqual(path.read_bytes(),b'\x01'*65536)
        warnings=outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery')
        self.assertEqual(len(warnings),1);self.assertIn('Recovery required',warnings[0])
        self.assertEqual(path.read_bytes(),b'\x01'*65536)
        replacement=self.root/'foreign';replacement.write_bytes(b'foreign claimed entity');replacement.replace(path)
        warnings=outcome.resume_completed_payload_retirement(self.session,'stock-ipod-recovery')
        self.assertEqual(len(warnings),1);self.assertIn('Recovery required',warnings[0])
        self.assertEqual(path.read_bytes(),b'foreign claimed entity')

    def test_namespace_is_exclusive_and_symlink_or_directory_replacement_cannot_be_retired(self):
        with self.assertRaises(FileExistsError):outcome.begin_recovery(self.session,self.directory)
        self.complete();directory=self.root/self.directory
        moved=directory.with_name('preserved');directory.rename(moved);directory.mkdir()
        with self.assertRaisesRegex(RuntimeError,'directory changed'):self.evidence.retire(self.session)
        directory.rmdir();directory.symlink_to(moved,target_is_directory=True)
        with self.assertRaises((OSError,RuntimeError)):self.evidence.retire(self.session)
        self.assertTrue((moved/'iTunesDB.before').exists())


class PartialReceiptAppleDoubleRetirement(unittest.TestCase):
    """Generated FAT companion entities never confer broad cleanup authority."""

    def fixture(self, family, *, sealed=True):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        session=DeviceSession(root,[],create=False)
        directory=Path('.soundbox')/family/'generated-partial-companion'
        evidence=outcome.begin_recovery(session,directory)
        session.atomic_write(directory/'plan.json',b'{"transaction_state":"executing"}')
        payload=directory/'iTunesDB.before'
        session.atomic_write(payload,b'generated original catalog bytes')
        evidence=evidence.remember(session,(payload,))
        wanted={key:dict(name='Generated fixture',tracks=['logical-fixture'])
                for key in ('native-fixture','native-other')}
        reference=None
        if sealed:
            kind=('soundbox-dual-partial-export' if family=='dual-recovery'
                  else 'soundbox-ipod-partial-export')
            reference=outcome.write_partial_export_receipt(session,directory,
                dict(kind=kind,version=1,intended_playlists=wanted))
        outcome.record_outcome(session,directory,'committed')
        return root,session,directory,evidence,payload,wanted,reference

    def companion(self,session,directory,*,valid=True):
        path=directory/'._partial-export.json'
        raw=(struct.pack('>II16sHIII',0x00051607,0x00020000,b'Mac OS X        ',1,9,38,32)+b'\0'*32
             if valid else b'foreign data with an AppleDouble-like filename')
        session.atomic_write(path,raw)
        return path,raw,stock_delete.capture(session,path)

    def assert_retires(self,evidence,session):
        failure=None
        try:evidence.retire(session)
        except RuntimeError as error:failure=str(error)
        self.assertIsNone(failure,'A sealed partial receipt companion must not block cleanup: '+str(failure))

    def acknowledge(self,session,directory,wanted,reference):
        previous={key:dict(row,partial_export_receipts=[reference]) for key,row in wanted.items()}
        retired=outcome.retire_satisfied_partial_exports(session,previous,wanted,
            catalog_sha256='a'*64,require_current=session.revalidate,native_playlists=wanted)
        self.assertEqual(retired,{directory.as_posix()})

    def test_sealed_partial_companion_preserves_receipt_and_retires_payloads(self):
        for family in ('stock-ipod-recovery','dual-recovery'):
            with self.subTest(family=family):
                root,session,directory,evidence,payload,_wanted,_reference=self.fixture(family)
                path,raw,captured=self.companion(session,directory)
                receipt=stock_delete.capture(session,directory/'partial-export.json')
                receipt_bytes=(root/directory/'partial-export.json').read_bytes()
                self.assert_retires(evidence,session)
                self.assertFalse((root/payload).exists())
                self.assertEqual((root/path).read_bytes(),raw)
                self.assertEqual(stock_delete.capture(session,path),captured)
                self.assertEqual(stock_delete.capture(session,directory/'partial-export.json'),receipt)
                self.assertEqual((root/directory/'partial-export.json').read_bytes(),receipt_bytes)
                plan=json.loads((root/directory/'plan.json').read_bytes())
                self.assertTrue(plan['payload_retirement']['complete'])
                self.assertEqual({row.name for row in (root/directory).iterdir()},
                    {'plan.json','partial-export.json','._partial-export.json'})

    def test_companion_after_actual_receipt_ack_remains_bound_metadata(self):
        for family in ('stock-ipod-recovery','dual-recovery'):
            with self.subTest(family=family):
                root,session,directory,evidence,_payload,wanted,reference=self.fixture(family)
                evidence.retire(session)
                path,raw,captured=self.companion(session,directory)
                self.acknowledge(session,directory,wanted,reference)
                self.assertFalse((root/directory/'partial-export.json').exists())
                self.assert_retires(evidence,session)
                self.assertEqual((root/path).read_bytes(),raw)
                self.assertEqual(stock_delete.capture(session,path),captured)
                plan=json.loads((root/directory/'plan.json').read_bytes())
                self.assertEqual(plan['partial_export_receipt_retired']['receipt_sha256'],reference['seal']['sha256'])
                self.assertTrue(plan['payload_retirement']['complete'])

    def test_unbound_or_malformed_partial_companion_preserves_all_payloads(self):
        for family in ('stock-ipod-recovery','dual-recovery'):
            for sealed in (False,True):
                with self.subTest(family=family,sealed=sealed):
                    root,session,directory,evidence,payload,_wanted,_reference=self.fixture(family,sealed=sealed)
                    path,raw,captured=self.companion(session,directory,valid=not sealed)
                    before=stock_delete.capture(session,payload)
                    with mock.patch.object(stock_delete,'retire',wraps=stock_delete.retire) as retirement:
                        with self.assertRaisesRegex(RuntimeError,'[Uu]nknown|unrecognized'):
                            evidence.retire(session)
                    retirement.assert_not_called()
                    self.assertEqual(stock_delete.capture(session,payload),before)
                    self.assertEqual((root/payload).read_bytes(),b'generated original catalog bytes')
                    self.assertEqual((root/path).read_bytes(),raw)
                    self.assertEqual(stock_delete.capture(session,path),captured)

    def test_stale_partial_receipt_does_not_adopt_valid_companion(self):
        root,session,directory,evidence,payload,_wanted,_reference=self.fixture('stock-ipod-recovery')
        path,raw,captured=self.companion(session,directory)
        receipt=root/directory/'partial-export.json'
        replacement=root/'replacement-receipt';replacement.write_bytes(receipt.read_bytes());replacement.replace(receipt)
        before=stock_delete.capture(session,payload)
        with mock.patch.object(stock_delete,'retire',wraps=stock_delete.retire) as retirement:
            with self.assertRaisesRegex(RuntimeError,'Unknown or replaced partial intention'):
                evidence.retire(session)
        retirement.assert_not_called()
        self.assertEqual(stock_delete.capture(session,payload),before)
        self.assertEqual((root/path).read_bytes(),raw)
        self.assertEqual(stock_delete.capture(session,path),captured)

    def test_invalid_retired_receipt_ack_cannot_adopt_companion(self):
        for mutation in ('receipt_sha256','kind','version'):
            with self.subTest(mutation=mutation):
                root,session,directory,evidence,_payload,wanted,reference=self.fixture('dual-recovery')
                evidence.retire(session)
                self.acknowledge(session,directory,wanted,reference)
                path,raw,captured=self.companion(session,directory)
                plan=json.loads((root/directory/'plan.json').read_bytes())
                plan['partial_export_receipt_retired'][mutation]={'receipt_sha256':'b'*64,'kind':'foreign-ack','version':2}[mutation]
                session.atomic_write(directory/'plan.json',json.dumps(plan).encode())
                with mock.patch.object(stock_delete,'retire',wraps=stock_delete.retire) as retirement:
                    with self.assertRaisesRegex(RuntimeError,'Unknown or replaced partial intention'):
                        evidence.retire(session)
                retirement.assert_not_called()
                self.assertEqual((root/path).read_bytes(),raw)
                self.assertEqual(stock_delete.capture(session,path),captured)

    def test_deleted_intention_preserves_unretired_receipt_payload_and_journal(self):
        for family in ('stock-ipod-recovery','dual-recovery'):
            with self.subTest(family=family):
                root,session,directory,_evidence,payload,wanted,reference=self.fixture(family)
                companion,_,_=self.companion(session,directory)
                paths=(directory/'plan.json',directory/'partial-export.json',payload,companion)
                before={path:((root/path).read_bytes(),stock_delete.capture(session,path)) for path in paths}
                previous={key:dict(row,partial_export_receipts=[reference]) for key,row in wanted.items()}
                current=mock.Mock(wraps=session.revalidate)
                with (mock.patch.object(DeviceSession,'atomic_write',side_effect=AssertionError('Deleted intention must not be acknowledged')),
                      mock.patch.object(stock_delete,'retire',side_effect=AssertionError('Unretired payloads must remain exact'))):
                    retired=outcome.retire_satisfied_partial_exports(session,previous,{},catalog_sha256='a'*64,
                        require_current=current,native_playlists={})
                self.assertEqual(retired,set())
                current.assert_called_once_with()
                self.assertEqual({path:((root/path).read_bytes(),stock_delete.capture(session,path)) for path in paths},before)

    def test_incomplete_or_foreign_intention_is_never_acknowledged(self):
        for family in ('stock-ipod-recovery','dual-recovery'):
            for case in ('present','mixed','stale'):
                with self.subTest(family=family,case=case):
                    root,session,directory,_evidence,payload,wanted,reference=self.fixture(family)
                    if case=='stale':
                        receipt=root/directory/'partial-export.json'
                        replacement=root/'replacement-receipt';replacement.write_bytes(receipt.read_bytes());replacement.replace(receipt)
                    paths=(directory/'plan.json',directory/'partial-export.json',payload)
                    before={path:((root/path).read_bytes(),stock_delete.capture(session,path)) for path in paths}
                    previous={key:dict(row,partial_export_receipts=[reference]) for key,row in wanted.items()}
                    current=({} if case=='stale' else
                             dict(list(wanted.items())[:1]) if case=='mixed' else wanted)
                    with (mock.patch.object(DeviceSession,'atomic_write',side_effect=AssertionError('Incomplete intention must not be acknowledged')),
                          mock.patch.object(stock_delete,'retire',side_effect=AssertionError('Unretired payloads must remain exact'))):
                        with self.assertRaisesRegex(RuntimeError,'Unfinished|Unknown or replaced'):
                            outcome.retire_satisfied_partial_exports(session,previous,current,catalog_sha256='a'*64,
                                require_current=session.revalidate,native_playlists=current)
                    self.assertEqual({path:((root/path).read_bytes(),stock_delete.capture(session,path)) for path in paths},before)

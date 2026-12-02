"""Startup recovery discovers each independently authorized tag edit domain."""
from dataclasses import asdict,replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import get_ident
from types import SimpleNamespace
import unittest
from unittest import mock

from desktop.tag_controller import TagEditController
from desktop.task_owner import TaskOwner
from desktop.workers import RefreshWorker
from soundbox import rekordbox_tag_definitions as definitions
from soundbox import rekordbox_tag_order as order
from soundbox.library import Library
from soundbox.rekordbox_write import _inactive_journal_proof, _owned_inactive_journal
from tests import test_native_tag_order_writer as order_fixture


class TagDeletionRecovery(unittest.TestCase):
    def test_startup_recovers_delete_journal_only_with_its_own_authority(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area)
            lib = SimpleNamespace(source=root / 'master.db', source_library_id='library')
            authority_path = root / 'rekordbox-tag-definition-delete-authority.json'
            authority_path.write_text(json.dumps({'library_id':'library'}))
            (root / 'transaction.json').write_text(json.dumps({'format': definitions.DELETE_FORMAT}))
            authority = SimpleNamespace(library_id='library')
            owner = SimpleNamespace(data_root=root, _write_root=lambda _: root)
            owner._recover_pending = lambda library: TagEditController._recover_pending(owner, library)
            with mock.patch.object(definitions, 'load_deletion_authority', return_value=authority) as load, \
                    mock.patch.object(definitions, 'TagDeletionStore') as store:
                TagEditController.recover_before_read(owner, lib.source)
                self.assertEqual(load.call_count, 2)
                load.assert_called_with(authority_path, lib.source, 'library')
                store.assert_called_once_with(authority, root)
                store.return_value.recover.assert_called_once_with()
            with mock.patch.object(definitions, 'load_deletion_authority', return_value=None), \
                    mock.patch.object(definitions, 'TagDeletionStore') as store:
                with self.assertRaisesRegex(RuntimeError, 'accepted library authority'):
                    owner._recover_pending(lib)
                store.assert_not_called()
            self.assertTrue((root / 'transaction.json').exists())

    def test_metadata_recovery_uses_its_own_authority_and_common_data_root(self):
        from soundbox import rekordbox_metadata_store as metadata
        with tempfile.TemporaryDirectory() as area:
            root = Path(area)
            lib = SimpleNamespace(source=root / 'master.db', source_library_id='library')
            authority = SimpleNamespace(library_id='library')
            (root / 'transaction.json').write_text(json.dumps({'format': metadata.FORMAT}))
            (root / 'rekordbox-metadata-authority.json').write_text(json.dumps({'library_id':'library'}))
            owner = SimpleNamespace(data_root=root, _write_root=lambda _: root)
            owner._recover_pending = lambda library: TagEditController._recover_pending(owner, library)
            with mock.patch.object(metadata, 'load_authority', return_value=authority) as load, \
                    mock.patch.object(metadata, 'SourceMetadataStore') as store:
                TagEditController.recover_before_read(owner, lib.source)
                load.assert_called_with(root / 'rekordbox-metadata-authority.json', lib.source, 'library')
                store.assert_called_once_with(authority, root)
                store.return_value.recover.assert_called_once_with()
            with mock.patch.object(metadata, 'load_authority', return_value=None), \
                    mock.patch.object(metadata, 'SourceMetadataStore') as store:
                with self.assertRaisesRegex(RuntimeError, 'accepted library authority'):
                    owner._recover_pending(lib)
                store.assert_not_called()

    def test_only_exact_delete_receipt_recognizes_an_inactive_sqlite_journal(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area); database = root / 'master.db'
            database.write_bytes(b'synthetic source identity')
            database.with_name('master.db-journal').write_bytes(b'\0' * 512)
            info = database.stat()
            record = dict(format=definitions.DELETE_FORMAT, source=str(database), library_id='library',
                          source_file_id=[info.st_dev, info.st_ino], outcome='committed',
                          inactive_sqlite_journal=_inactive_journal_proof(database))
            receipt = root / 'last-result.json'
            for format_name in (definitions.DELETE_FORMAT, 'soundbox-native-tag-repair-v1',
                                'soundbox-native-metadata-v1', 'soundbox-native-mytag-v1'):
                record['format'] = format_name
                receipt.write_text(json.dumps(record))
                self.assertTrue(_owned_inactive_journal(database, root, 'library'))
            database.with_name('master.db-journal').write_bytes(b'\0' * 513)
            self.assertFalse(_owned_inactive_journal(database, root, 'library'))


class TagOrderStartupRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtWidgets import QFrame
        self.fixture=order_fixture.NativeTagOrder();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.window=QFrame();self.addCleanup(self.close)
        self.data=self.fixture.root/'state';self.data.mkdir()
        self.controller=TagEditController(self.data,self.window,store_factory=lambda _:None)
        self.authority=self.data/'rekordbox-tag-order-authority.json'
        self.authority.write_text(json.dumps(asdict(self.fixture.authority)))
        context=SimpleNamespace(source=self.fixture.source,source_library_id=self.fixture.authority.library_id)
        self.store=order.TagOrderStore(self.fixture.authority,self.controller._write_root(context))

    def close(self):
        self.controller.owner.drain();self.window.deleteLater();self.app.processEvents()

    def refresh(self,read):
        worker=RefreshWorker(self.fixture.source);worker.preflight=self.controller.recover_before_read
        worker.native_reader=SimpleNamespace(read_live=read)
        owner=TaskOwner(self.window);owner.adopt(worker);worker.start();owner.drain();owner.deleteLater()
        return worker.result,worker.error

    def _process_loss_then_startup(self,phase):
        before,rows=self.fixture.snapshot();request=self.fixture.root/'request.json';request.write_text(json.dumps(self.fixture.request))
        program='''
import json,os,sys
from pathlib import Path
from soundbox import rekordbox_tag_order as order,rekordbox_tag_definitions as definitions
authority_path,request_path,recovery,phase=map(str,sys.argv[1:])
raw=json.loads(Path(authority_path).read_text());source=Path(raw['database'])
authority=order.load_authority(Path(authority_path),source,raw['library_id'])
assert authority is not None
definitions._assert_closed=lambda:None
definitions._installed_version=lambda:order.NATIVE_VERSION
def interrupt(current):
    if current==phase:os._exit(71)
definitions._fault=interrupt
order.TagOrderStore(authority,Path(recovery)).apply(json.loads(Path(request_path).read_text()))
raise SystemExit('Process-loss boundary was not reached')
'''
        child=subprocess.run([sys.executable,'-c',program,str(self.authority),str(request),str(self.store.root),phase],
                             capture_output=True,text=True,timeout=30)
        self.assertEqual(child.returncode,71,child.stderr)
        self.assertTrue(self.store.journal.is_file());observed=[];threads=[]
        def read(source,**_options):
            self.assertEqual(Path(source),self.fixture.source)
            self.assertFalse(self.store.journal.exists(),'Reader ran before accepted order recovery')
            observed.append(self.fixture.snapshot());threads.append(get_ident())
            return Library({},[],source,source_kind='rekordbox-db',source_library_id=self.fixture.authority.library_id)
        self.assertIsNone(self.controller.lib)
        self.assertEqual(list(self.data.glob('*authority.json')),[self.authority])
        result,error=self.refresh(read);self.assertFalse(error,error);self.assertIsNotNone(result)
        self.assertTrue(observed);self.assertNotIn(get_ident(),threads)
        after,changed=observed[0]
        if phase=='before-commit':self.assertEqual((after,changed),(before,rows))
        else:
            self.assertEqual((before['schema'],before['metadata']),(after['schema'],after['metadata']))
            self.assertEqual({key:value for key,value in before['tables'].items() if key not in ('djmdMyTag','agentRegistry')},
                             {key:value for key,value in after['tables'].items() if key not in ('djmdMyTag','agentRegistry')})
            before_tags={row['ID']:row for row in rows['djmdMyTag']}
            for row in changed['djmdMyTag']:
                expected=before_tags[row['ID']]
                if row['ID'] in ('12','11'):
                    index=('12','11').index(row['ID'])
                    expected={**expected,'Seq':index+1,'updated_at':order_fixture.CLOCKS[0][index],'rb_local_usn':42+index}
                self.assertEqual(row,expected)
            for old,new in zip(rows['agentRegistry'],changed['agentRegistry'],strict=True):
                self.assertEqual(new,{**old,'int_1':43} if old['registry_id']=='localUpdateCount' else old)
        with mock.patch.object(order.TagOrderStore,'apply',side_effect=AssertionError('Startup reapplied an acknowledged edit')):
            result,error=self.refresh(read)
        self.assertFalse(error,error);self.assertIsNotNone(result)
        self.assertEqual(observed,[(after,changed),(after,changed)])

    def test_only_order_authority_recovers_real_process_loss_before_commit_before_reader(self):
        self._process_loss_then_startup('before-commit')

    def test_only_order_authority_recovers_real_process_loss_after_commit_without_reapply(self):
        self._process_loss_then_startup('after-commit')

    def test_disabled_foreign_unverified_and_malformed_order_permissions_never_dispatch(self):
        values=[asdict(replace(self.fixture.authority,accepted=False)),
                asdict(replace(self.fixture.authority,database=str(self.fixture.root/'other.db'))),
                asdict(replace(self.fixture.authority,protocol_profile='unverified')),None]
        for value in values:
            with self.subTest(authority=value):
                self.authority.write_text(json.dumps(value) if value is not None else '{')
                with mock.patch.object(self.controller,'_recover_pending') as recover:
                    self.controller.recover_before_read(self.fixture.source)
                recover.assert_not_called()

    def test_unknown_or_foreign_domain_journal_blocks_reader_without_borrowing_order_permission(self):
        self.store.root.mkdir(parents=True,exist_ok=True)
        before=self.fixture.snapshot()
        for format_name in ('unknown',definitions.DELETE_FORMAT):
            with self.subTest(format=format_name):
                raw=json.dumps({'format':format_name}).encode();self.store.journal.write_bytes(raw)
                read=mock.Mock(side_effect=AssertionError('Unreconciled source was read'))
                result,error=self.refresh(read)
                self.assertIsNone(result);self.assertTrue(error);read.assert_not_called()
                self.assertEqual(self.store.journal.read_bytes(),raw);self.assertEqual(self.fixture.snapshot(),before)

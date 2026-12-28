"""Accepted empty USB setup keeps device/source ownership through both workers."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QMessageBox

from desktop.devices import DeviceFacts
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.cdj_transaction import Change
from tests.test_cdj_delete_ui import Host


class CdjInitializeUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.facts=DeviceFacts(volume_uuid='generated-volume',writable=True)
        self.facts_mock=self.enterContext(mock.patch('desktop.cdj.device_facts',return_value=self.facts))
        self.plan=SimpleNamespace(changes=[Change('PIONEER/export.pdb',None,'1'*64,1)],requires_commit=True,overwritten_playlists=(),close=mock.Mock())
        self.prepare=self.enterContext(mock.patch('soundbox.cdj_export.plan_initialize',return_value=self.plan))
        self.commit=self.enterContext(mock.patch('soundbox.cdj_transaction.commit',return_value={'done':True}))
        self.warning=self.enterContext(mock.patch('desktop.cdj.QMessageBox.warning'))
        self.workers=[];self.addCleanup(lambda:[w.deleteLater() for w in self.workers])

    def host(self,role='generic_usb'):
        host=Host(self.root,role);host.settings={'cdj_my_settings':{'PLAYER':{'fixture':1}}}
        host._device_coordinator=SimpleNamespace(mounts={host.dev:DeviceSessionIdentity(host.dev,7)})
        host._state_repository=SimpleNamespace(generation=1,area=SimpleNamespace(generation=1))
        proof=SimpleNamespace(state='missing',target=Path(host.dev),volume_uuid='generated-volume',
                              target_role=role,mount_identity=(7,42))
        return host,proof

    def deliver(self,host):
        worker=host.started[-1][0];self.workers.append(worker);worker.run();worker.finished.emit()
        return worker

    def test_suspended_attachment_cannot_initialize_or_start_recovery(self):
        host, proof = self.host()
        self.addCleanup(host.deleteLater)
        host._cdj_write_failures = {host.dev: host._device_coordinator.mounts[host.dev]}
        host._begin_cdj_initialize(host.dev, expected_setup=proof)
        host._recover_cdj(host.dev)
        self.assertFalse(host.started)
        self.prepare.assert_not_called()
        self.commit.assert_not_called()

    def test_explicit_recovery_restores_catalogs_and_keeps_verified_assets_for_retry(self):
        import errno
        import uuid
        from soundbox import cdj_transaction as tx
        from soundbox.cdj_usb import DATABASE_FILES

        host, _ = self.host()
        self.addCleanup(host.deleteLater)
        target = Path(host.dev)
        target.mkdir()
        token = target.stat().st_dev
        volume = str(uuid.uuid4())
        host._device_mount_tokens[host.dev] = token
        host._device_coordinator.mounts[host.dev] = DeviceSessionIdentity(host.dev, token)
        self.facts_mock.return_value = DeviceFacts(volume_uuid=volume, writable=True)
        root = host._data_file.parent / 'cdj-recovery'
        candidate = self.root / 'candidate'
        profile = 'PIONEER/MYSETTING.DAT'
        originals = (*DATABASE_FILES, profile)
        assets = ('Contents/Artist/track.wav', 'PIONEER/USBANLZ/P001/00000001/ANLZ0000.DAT')
        for name in (*originals, *assets):
            (candidate / name).parent.mkdir(parents=True, exist_ok=True)
            (candidate / name).write_bytes(b'new ' + name.encode())
            if name in originals:
                (target / name).parent.mkdir(parents=True, exist_ok=True)
                (target / name).write_bytes(b'old ' + name.encode())

        def plan():
            session = tx.CdjSession(target, [], token=token, volume_uuid=volume)
            return tx.make_plan(session, candidate, selection=[{'key': 'test'}], db_id=42,
                                view={'tracks': 1, 'playlists': [{'folder': False}]},
                                recovery_root=root, allowed_profile_changes={profile})

        interrupted = plan()
        with (mock.patch.object(tx, '_verify_published', side_effect=OSError(errno.EIO, 'offline')),
              self.assertRaises(OSError) as raised):
            tx._commit(interrupted, should_cancel=lambda: False, on_progress=lambda *_: None)
        self.assertTrue(tx.destination_write_failed(raised.exception))
        self.assertTrue((target / tx.JOURNAL).is_file())
        inodes = {name: (target / name).stat().st_ino for name in assets}
        with mock.patch('desktop.cdj.QMessageBox.question', return_value=QMessageBox.Yes) as question:
            host._recover_cdj(host.dev)
            preview = self.deliver(host)
            self.assertEqual(preview.result['state'], 'executing')
            question.assert_called_once()
            self.assertIsNone(self.deliver(host).result)
        self.warning.assert_not_called()
        self.assertFalse((target / tx.JOURNAL).exists())
        self.assertFalse((target / tx.MANIFEST).exists())
        for name in originals:
            self.assertEqual((target / name).read_bytes(), b'old ' + name.encode())
        for name in assets:
            self.assertTrue((target / name).is_file(), name)
            self.assertEqual((target / name).stat().st_ino, inodes[name])
            self.assertEqual((target / name).read_bytes(), (candidate / name).read_bytes())
        session = tx.CdjSession(target, [], token=token, volume_uuid=volume)
        proof = tx.reusable_proof(session, root)
        self.assertEqual(set(proof['files']), set(assets))
        retry = plan()
        self.assertFalse(set(assets).intersection(change.path for change in retry.changes))
        for name in assets:
            self.assertTrue(retry.manifest['files'][name]['owned'])

        # The retry has no asset changes. A second rollback must still
        # preserve the paired evidence for the original verified copies.
        with (mock.patch.object(tx, '_verify_published', side_effect=OSError(errno.EIO, 'offline')),
              self.assertRaises(OSError)):
            tx._commit(retry, should_cancel=lambda: False, on_progress=lambda *_: None)
        with mock.patch('desktop.cdj.QMessageBox.question', return_value=QMessageBox.Yes):
            host._recover_cdj(host.dev)
            self.assertEqual(self.deliver(host).result['state'], 'executing')
            self.assertIsNone(self.deliver(host).result)
        self.warning.assert_not_called()
        repeated = plan()
        for name in assets:
            self.assertTrue(repeated.manifest['files'][name]['owned'])
            self.assertEqual((target / name).stat().st_ino, inodes[name])

    def test_recovery_confirmation_cannot_authorize_a_failed_or_replaced_mount(self):
        for failed in (True, False):
            with self.subTest(failed=failed):
                host, _ = self.host()
                self.addCleanup(host.deleteLater)
                self.warning.reset_mock()

                def confirm(*args):
                    mounts = host._device_coordinator.mounts
                    if failed:
                        host._cdj_write_failures = {host.dev: mounts[host.dev]}
                    else:
                        mounts[host.dev] = DeviceSessionIdentity(host.dev, 7)
                    return QMessageBox.Yes

                preview = {'state': 'executing', 'files': 1}
                with (mock.patch('soundbox.cdj_transaction.CdjSession') as session,
                      mock.patch('soundbox.cdj_transaction.recover', return_value=preview) as recover,
                      mock.patch('desktop.cdj.QMessageBox.question', side_effect=confirm) as question):
                    host._recover_cdj(host.dev)
                    self.deliver(host)
                    question.assert_called_once()
                    self.assertEqual(len(host.started), 1)
                    recover.assert_called_once_with(session.return_value, mock.ANY, dry_run=True)
                    self.assertFalse(host._exporting)
                    self.warning.assert_called_once_with(host, 'CDJ USB operation stopped', mock.ANY)
                    self.assertEqual(host._flash_status.call_args.args[0], 'CDJ USB operation stopped')

    def test_generic_usb_configure_only_empty_native_assets_without_source_capture_or_format(self):
        for role in ('generic_usb','ipod_usb'):
            with self.subTest(role=role),mock.patch('soundbox.cdj_source.capture_metadata',side_effect=AssertionError('source capture')),\
                    mock.patch('soundbox.usb_format.capture',side_effect=AssertionError('format')):
                host,proof=self.host(role);self.prepare.reset_mock();self.commit.reset_mock()
                host.tag_controller=SimpleNamespace(owned=True,pending=[{'error':'Unrelated queued tag'}])
                host._begin_cdj_initialize(host.dev,target_role=role,expected_setup=proof)
                if role == 'ipod_usb':
                    self.assertEqual(host.started, [])
                    self.prepare.assert_not_called()
                    self.commit.assert_not_called()
                    continue
                self.assertEqual(host.started[-1][2],'plan-cdj-initialize')
                self.prepare.assert_not_called();self.commit.assert_not_called()
                host.settings['cdj_my_settings']['PLAYER']['fixture']=2
                self.deliver(host)
                options=self.prepare.call_args.kwargs
                self.assertEqual((options['token'],options['volume_uuid'],options['target_role']),
                                 (7,'generated-volume',role))
                self.assertIs(options['expected_setup'],proof)
                self.assertEqual(options['profile'],{'PLAYER':{'fixture':1}})
                self.assertIn(host.lib.source,options['sources'])
                self.assertEqual(options['name'],'device')
                self.assertEqual(host.started[-1][2],'commit-cdj-initialize')
                self.commit.assert_not_called();self.deliver(host)
                self.commit.assert_called_once_with(self.plan,should_cancel=mock.ANY,on_progress=mock.ANY)
                self.assertEqual(host._flash_status.call_args.args[0],'USB configured for CDJ export ✓')
                self.assertNotIn('Sync',host._flash_status.call_args.args[0])

    def test_stale_or_nonmissing_confirmation_never_starts_a_worker(self):
        for field,value in [('state','configured'),('target',Path('/other')),('volume_uuid','other'),
                            ('target_role','ipod_usb'),('mount_identity',(8,42))]:
            with self.subTest(field=field):
                host,proof=self.host();setattr(proof,field,value)
                host._begin_cdj_initialize(host.dev,expected_setup=proof)
                self.assertEqual(host.started,[])
        self.prepare.assert_not_called();self.commit.assert_not_called()

    def test_unwritable_or_busy_target_never_releases_or_starts_device_work(self):
        for busy in (False,True):
            with self.subTest(busy=busy):
                host,proof=self.host();host._device_operation_owned.return_value=busy
                self.facts_mock.return_value=replace(self.facts,writable=busy)
                host._begin_cdj_initialize(host.dev,expected_setup=proof)
                self.assertEqual(host.started,[]);host._release_eject_ready.assert_not_called()
        self.facts_mock.return_value=self.facts

    def test_discovery_deferral_keeps_exact_role_and_proof_and_refuses_a_remount(self):
        for remount in (False,True):
            with self.subTest(remount=remount):
                host,proof=self.host('generic_usb');callbacks=[]
                host._defer_device_operation_until_scan_finishes.side_effect=lambda callback,**_:callbacks.append(callback) or True
                host._begin_cdj_initialize(host.dev,target_role='generic_usb',expected_setup=proof)
                self.assertEqual(host.started,[])
                if remount:host._device_mount_tokens[host.dev]=8
                host._defer_device_operation_until_scan_finishes.side_effect=None
                host._defer_device_operation_until_scan_finishes.return_value=False;callbacks.pop()()
                self.assertEqual(bool(host.started),not remount)
                if not remount:
                    self.deliver(host);self.assertIs(self.prepare.call_args.kwargs['expected_setup'],proof)
                    host.started[-1][0].cancel();self.deliver(host)

    def test_source_restore_and_mount_changes_before_planning_refuse(self):
        for change in ('source','restore','mount','uuid','profile'):
            with self.subTest(change=change):
                host,proof=self.host();self.prepare.reset_mock()
                host._begin_cdj_initialize(host.dev,expected_setup=proof)
                if change=='source':host.lib.source_library_id='other'
                elif change=='restore':host._state_repository.area.generation+=1
                elif change=='mount':host._device_coordinator.mounts[host.dev]=DeviceSessionIdentity(host.dev,8)
                elif change=='uuid':self.facts_mock.return_value=replace(self.facts,volume_uuid='other')
                elif change=='profile':host._device_profiles.clear()
                self.deliver(host);self.prepare.assert_not_called();self.commit.assert_not_called()
                self.facts_mock.return_value=self.facts

    def test_an_existing_batch_cannot_be_hijacked_by_setup(self):
        host,proof=self.host();host._export_batch={'pending':[]}
        host._begin_cdj_initialize(host.dev,expected_setup=proof)
        self.assertEqual(host.started,[]);self.prepare.assert_not_called()

    def test_cancelled_planning_never_initializes_or_commits(self):
        host,proof=self.host();host._begin_cdj_initialize(host.dev,expected_setup=proof)
        host.started[-1][0].cancel();self.deliver(host)
        self.prepare.assert_not_called();self.commit.assert_not_called()
        self.assertEqual(host._flash_status.call_args.args[0],'USB configuration cancelled')

    def test_late_result_is_closed_when_mount_changes_before_plan_delivery(self):
        host,proof=self.host();host._begin_cdj_initialize(host.dev,expected_setup=proof)
        worker=host.started[-1][0];self.workers.append(worker);worker.run()
        host._device_mount_tokens[host.dev]=8;worker.finished.emit()
        self.plan.close.assert_called_once();self.commit.assert_not_called()
        self.assertEqual(len(host.started),1)

    def test_source_change_before_commit_never_publishes_and_closes_plan(self):
        host,proof=self.host();host._begin_cdj_initialize(host.dev,expected_setup=proof);self.deliver(host)
        host.lib.source=Path('/different/master.db');self.deliver(host)
        self.commit.assert_not_called();self.plan.close.assert_called_once()

    def test_navigation_and_ordinary_settings_save_do_not_cancel_accepted_configuration(self):
        host,proof=self.host('generic_usb')
        host._begin_cdj_initialize(host.dev,target_role='generic_usb',expected_setup=proof)
        host._state_repository.generation+=1;host._current_device_role='ipod_usb'
        self.deliver(host);self.deliver(host)
        self.commit.assert_called_once();host._present_usb_device.assert_not_called()
        self.assertEqual(host._flash_status.call_args.args[0],'USB configured for CDJ export ✓')

    def test_new_native_catalog_or_other_plan_failure_is_not_reported_as_configuration_success(self):
        host,proof=self.host();self.prepare.side_effect=ValueError('The USB already has a native library')
        host._begin_cdj_initialize(host.dev,expected_setup=proof);self.deliver(host)
        self.commit.assert_not_called();self.warning.assert_called_once()
        self.assertEqual(host._flash_status.call_args.args[0],'CDJ USB operation stopped')

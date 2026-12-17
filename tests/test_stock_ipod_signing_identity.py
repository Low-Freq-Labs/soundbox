"""Generated portable signing enrollment; no physical devices or real preferences."""
from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import plistlib
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from soundbox import stock_ipod_signing_identity as identity
from soundbox.stock_ipod_signing import StockSigningContext, sign_stock_database
from soundbox.sync import DeviceSession
from soundbox.device_staging import PublicationOwnershipLost


GUID = '0011223344556677'
OTHER = '8899AABBCCDDEEFF'


def signed_database(guid=GUID):
    raw = bytearray(0xF4 + 32)
    raw[:4] = b'mhbd'
    struct.pack_into('<II', raw, 4, 0xF4, len(raw))
    struct.pack_into('<I', raw, 0x10, 0x75)
    return sign_stock_database(bytes(raw), StockSigningContext(
        bytes.fromhex(guid), bytes(range(16)), bytes(range(12))))


class PortableSigningIdentity(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.target = self.root / 'generated-ipod'
        self.database = self.target / 'iPod_Control/iTunes/iTunesDB'
        self.database.parent.mkdir(parents=True)
        self.database.write_bytes(signed_database())
        self.preferences = self.root / 'generated-preferences.plist'
        self.preferences.write_bytes(plistlib.dumps({'Devices': {}}))
        self.portable = self.target / identity.IDENTITY_PATH
        self.session = DeviceSession(self.target, [], create=False)

    def resolve(self):
        return identity.resolve_stock_signing_identity(self.target, preferences_path=self.preferences)

    def publish(self, guid=GUID):
        return identity.publish_stock_signing_identity(self.session, guid,
            serial_number='GENERATED9ZU', model_number='MC297', firmware_version='2.0.4')

    def snapshot(self, **changes):
        value = dict(target=self.target, writable=True, identity_conflict=False,
            filesystem='msdos', usb_serial=GUID, usb_family='iPod Classic', serial_number='GENERATED9ZU',
            model='MC297', firmware_version='2.0.4',
            database_sha256=identity.hashlib.sha256(self.database.read_bytes()).hexdigest(),
            stock_format=identity.inspect_stock_write_format(self.database.read_bytes(), firewire_guid=GUID))
        return SimpleNamespace(**(value | changes))

    def enroll(self, snapshot=None, sources=(), revalidate=None, usb_mode='apple'):
        return identity.enroll_connected_stock_identity(snapshot or self.snapshot(), sources,
            usb_mode=usb_mode,
            expected_mount_identity=self.session.mount_identity,
            revalidate=revalidate or (lambda: None))

    def test_enrollment_is_complete_portable_and_does_not_change_native_catalog(self):
        before = self.database.read_bytes()
        self.assertTrue(self.publish())
        fields = json.loads(self.portable.read_bytes())
        self.assertEqual(fields['firewire_guid'], GUID)
        self.assertEqual(fields['serial_number'], 'GENERATED9ZU')
        self.assertEqual(fields['firmware_version'], '2.0.4')
        self.assertEqual(self.database.read_bytes(), before)
        self.assertEqual(self.resolve(), GUID)
        self.assertEqual(set(self.target.rglob('*')),
            {self.database, self.database.parent, self.database.parent.parent,
             self.portable, self.portable.parent})

    def test_existing_verified_file_is_preserved_byte_for_byte(self):
        self.publish()
        before = self.portable.stat()
        payload = self.portable.read_bytes()
        self.assertFalse(self.publish())
        after = self.portable.stat()
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertEqual(self.portable.read_bytes(), payload)

    def test_wrong_candidate_cannot_be_enrolled_or_used(self):
        with self.assertRaisesRegex(ValueError, 'does not verify'):
            self.publish(OTHER)
        self.assertFalse(self.portable.exists())
        self.assertEqual(self.resolve(), '')

    def test_file_from_other_ipod_cannot_sign_current_catalog(self):
        self.publish()
        self.database.write_bytes(signed_database(OTHER))
        self.assertEqual(self.resolve(), '')
        before = self.portable.read_bytes()
        with self.assertRaisesRegex(ValueError, 'preserved'):
            self.publish(OTHER)
        self.assertEqual(self.portable.read_bytes(), before)

    def test_full_signature_not_just_a_matching_header_is_required(self):
        self.publish()
        raw = bytearray(self.database.read_bytes())
        raw[-1] ^= 1
        self.database.write_bytes(raw)
        self.assertEqual(self.resolve(), '')

    def test_signed_but_invalid_database_framing_is_rejected(self):
        self.publish()
        raw = bytearray(self.database.read_bytes())
        struct.pack_into('<I', raw, 8, len(raw) + 1)
        self.database.write_bytes(sign_stock_database(bytes(raw), StockSigningContext(
            bytes.fromhex(GUID), bytes(range(16)), bytes(range(12)))))
        self.assertEqual(self.resolve(), '')

    def test_saved_apple_ids_are_candidates_only_and_require_current_signature(self):
        self.preferences.write_bytes(plistlib.dumps({'Devices': {
            OTHER: {'Device Class': 'iPod'}, GUID: {'Device Class': 'iPod'}}}))
        self.assertEqual(self.resolve(), GUID)
        self.assertFalse(self.portable.exists())
        self.database.write_bytes(signed_database('0123456789ABCDEF'))
        self.assertEqual(self.resolve(), '')

    def test_no_saved_device_or_unrelated_saved_device_never_invents_an_id(self):
        self.assertEqual(self.resolve(), '')
        self.preferences.write_bytes(plistlib.dumps({'Devices': {OTHER: {'Device Class': 'iPod'}}}))
        self.assertEqual(self.resolve(), '')

    def test_existing_sysinfo_id_can_be_verified_without_a_portable_file(self):
        metadata = self.target / 'iPod_Control/Device'
        metadata.mkdir()
        for name, payload in (
                ('SysInfo', ('FirewireGuid: 0x' + GUID + '\n').encode()),
                ('SysInfoExtended', plistlib.dumps({'FireWireGUID': '0x' + GUID}))):
            with self.subTest(name=name):
                path = metadata / name
                path.write_bytes(payload)
                self.assertEqual(self.resolve(), GUID)
                path.unlink()

    def test_foreign_malformed_directory_and_symlink_occupants_are_preserved(self):
        self.portable.parent.mkdir()
        foreign = self.root / 'foreign.txt'
        foreign.write_bytes(b'foreign untouched')
        for occupant in ('foreign', 'directory', 'symlink'):
            with self.subTest(occupant=occupant):
                if occupant == 'foreign':
                    self.portable.write_bytes(b'foreign untouched')
                elif occupant == 'directory':
                    self.portable.mkdir()
                else:
                    self.portable.symlink_to(foreign)
                with self.assertRaises((ValueError, OSError)):
                    self.publish()
                self.assertEqual(self.resolve(), '')
                self.assertEqual(foreign.read_bytes(), b'foreign untouched')
                if occupant == 'directory':
                    self.portable.rmdir()
                else:
                    self.portable.unlink()

    def test_symlink_parent_does_not_redirect_enrollment_or_reading(self):
        foreign = self.root / 'foreign'
        foreign.mkdir()
        self.portable.parent.symlink_to(foreign, target_is_directory=True)
        with self.assertRaises(OSError):
            self.publish()
        self.assertEqual(self.resolve(), '')
        self.assertEqual(list(foreign.iterdir()), [])

    def test_changed_catalog_during_resolution_does_not_publish_old_identity(self):
        self.publish()
        real = identity.inspect_stock_write_format

        def changed(raw, **options):
            result = real(raw, **options)
            self.database.write_bytes(signed_database(OTHER))
            return result

        with mock.patch.object(identity, 'inspect_stock_write_format', side_effect=changed):
            self.assertEqual(self.resolve(), '')

    def test_changed_catalog_during_enrollment_retires_only_own_new_file(self):
        real_output = identity.new_file_output
        from contextlib import contextmanager

        @contextmanager
        def changed(*args):
            with real_output(*args) as publication:
                publish = publication.publish

                def replaced():
                    publish()
                    self.database.write_bytes(signed_database(OTHER))

                publication.publish = replaced
                yield publication

        with mock.patch.object(identity, 'new_file_output', changed):
            with self.assertRaisesRegex(ValueError, 'changed during'):
                self.publish()
        self.assertFalse(self.portable.exists())
        self.assertEqual(self.database.read_bytes(), signed_database(OTHER))

    def test_replaced_mount_is_not_written(self):
        self.target.rename(self.root / 'previous-device')
        self.target.mkdir()
        with self.assertRaises(RuntimeError):
            self.publish()
        self.assertEqual(list(self.target.iterdir()), [])

    def test_oversized_and_malformed_observations_make_no_claim(self):
        self.portable.parent.mkdir()
        for raw in (b'x' * (16 * 1024 + 1), b'{broken', b'\xff', b'{}'):
            with self.subTest(size=len(raw)):
                self.portable.write_bytes(raw)
                self.assertEqual(self.resolve(), '')
        self.preferences.write_bytes(b'<?xml version="1.0"?><broken')
        self.assertEqual(self.resolve(), '')

    def test_optional_enrollment_failure_reports_media_commit_separately(self):
        observed = identity.inspect_stock_write_format(self.database.read_bytes(), firewire_guid=GUID)
        self.portable.parent.mkdir()
        self.portable.write_bytes(b'foreign')
        warning = identity.portable_identity_warning(self.session, observed)
        self.assertIn('not saved', warning)
        self.assertEqual(self.portable.read_bytes(), b'foreign')

    def test_rockbox_discovery_reads_small_candidate_and_demand_verifies_live_catalog(self):
        from desktop import devices
        (self.target / '.rockbox').mkdir()
        self.publish()
        tree = dict(IOObjectClass='IOUSBHostDevice', idVendor=1452, idProduct=0x1261,
            IORegistryEntryID=100, **{'USB Product Name': 'Rockbox media player',
                'USB Serial Number': 'A12345678'},
            IORegistryEntryChildren=[{'BSD Name': 'disk99s1'}])
        self.enterContext(mock.patch.multiple(devices, _INFO_CACHE={str(self.target): {
            'DeviceIdentifier': 'disk99s1', 'VolumeUUID': 'generated',
            'WritableVolume': True, 'WritableMedia': True}},
            _FS_CACHE={str(self.target): 'msdos'}, _PROFILE_CACHE={}, _IPOD_FACTS_CACHE={},
            _IPOD_FACTS_OWNERS={}))
        self.enterContext(mock.patch.object(devices, '_ioreg_records',
            side_effect=lambda *args: [tree] if 'Rockbox media player' in args else []))
        self.enterContext(mock.patch.object(devices, '_usb_identity_for_volume',
            side_effect=AssertionError('No Apple USB requests in Rockbox')))
        finder = self.enterContext(mock.patch.object(devices, '_classic_ipod_preferences', return_value={}))
        resolver = self.enterContext(mock.patch.object(devices, '_rockbox_signing_identity_for_volume',
            side_effect=lambda path: identity.resolve_stock_signing_identity(
                path, preferences_path=self.preferences)))
        cheap = devices.device_facts(self.target)
        self.assertEqual((cheap.usb_serial, cheap.firewire_guid), ('A12345678', GUID))
        profile = devices.device_profile(self.target)
        self.assertEqual(profile.kind, 'dual_boot')
        self.assertFalse(profile.stock_format.signature_verified)
        self.assertTrue(devices.device_export_readiness(profile, cheap, 10).ready)
        resolver.assert_not_called()
        fresh = devices.device_facts(self.target, resolve_signing=True)
        self.assertEqual(fresh.firewire_guid, GUID)
        self.assertEqual(resolver.call_count, 1)
        self.assertEqual(finder.call_args.args[0], 'A12345678')
        self.assertEqual((fresh.hardware_serial, fresh.firmware_version), ('', ''))
        self.database.write_bytes(signed_database(OTHER))
        refused = devices.device_facts(self.target, resolve_signing=True)
        self.assertEqual(refused.firewire_guid, '')
        self.assertFalse(devices.device_export_readiness(profile, refused, 10).ready)
        self.assertEqual(resolver.call_count, 2)

    def test_rockbox_usb_serial_never_becomes_an_apple_id_even_when_sixteen_hex_digits(self):
        from desktop import devices
        tree = dict(IOObjectClass='IOUSBHostDevice', idVendor=1452, idProduct=0x1261,
            IORegistryEntryID=100, **{'USB Product Name': 'Rockbox media player',
                'USB Serial Number': GUID}, IORegistryEntryChildren=[{'BSD Name': 'disk99s1'}])
        observed = devices._ipod_hardware_for_bsd([tree], 'disk99s1')
        self.assertEqual(observed['usb_mode'], 'rockbox')
        self.assertEqual(observed['firewire_guid'], '')
        self.assertEqual(devices._ipod_hardware_for_bsd([tree], 'disk77s1'), {})
        tree['idVendor'] = 123
        self.assertEqual(devices._ipod_hardware_for_bsd([tree], 'disk99s1'), {})

    def test_ioreg_dictionary_root_is_supported_without_a_global_query(self):
        from desktop import devices
        import subprocess
        raw = {'IOObjectClass': 'IOUSBHostDevice', 'IORegistryEntryChildren': []}
        with mock.patch.object(devices.subprocess, 'run', return_value=
                subprocess.CompletedProcess([], 0, plistlib.dumps(raw), b'')):
            self.assertEqual(devices._ioreg_records('-r', '-n', 'Rockbox media player'), [raw])

    def test_connected_apple_snapshot_enrolls_once_and_rockbox_connection_stays_read_only(self):
        self.assertFalse(self.enroll(self.snapshot(usb_serial='A12345678')))
        self.assertFalse(self.enroll(self.snapshot(usb_serial=GUID), usb_mode='rockbox'))
        self.assertFalse(self.enroll(self.snapshot(usb_serial=GUID), usb_mode=''))
        self.assertFalse(self.portable.exists())
        self.assertTrue(self.enroll())
        self.assertFalse(self.enroll())

    def minimal_file(self, **extra):
        self.portable.parent.mkdir(exist_ok=True)
        self.portable.write_text(json.dumps(dict(profile='soundbox-ipod-identity-v1',
            firewire_guid=GUID, **extra)))

    def test_apple_connection_fills_existing_minimal_record_without_catalog_or_export(self):
        self.minimal_file(unknown={'retained': [1, 'value']})
        snapshot = self.snapshot()
        self.database.unlink()
        self.assertTrue(self.enroll(snapshot))
        fields = json.loads(self.portable.read_bytes())
        self.assertEqual(fields['unknown'], {'retained': [1, 'value']})
        self.assertEqual({key: fields[key] for key in ('firewire_guid', 'serial_number',
            'model_number', 'firmware_version', 'family', 'generation', 'dac_name')},
            dict(firewire_guid=GUID, serial_number='GENERATED9ZU', model_number='MC297',
                 firmware_version='2.0.4', family='iPod Classic',
                 generation='Late 2009 (160 GB)', dac_name='Cirrus Logic CS42L55'))
        before = self.portable.read_bytes(), self.portable.stat().st_ino, self.portable.stat().st_mtime_ns
        self.assertFalse(self.enroll(snapshot))
        self.assertEqual(before, (self.portable.read_bytes(), self.portable.stat().st_ino,
                                  self.portable.stat().st_mtime_ns))
        self.assertFalse(self.database.exists())

    def test_partial_record_can_fill_later_connection_without_erasing_prior_facts(self):
        self.assertTrue(self.enroll(self.snapshot(serial_number='', model='', firmware_version='')))
        self.assertTrue(self.enroll(self.snapshot(model='')))
        fields = json.loads(self.portable.read_bytes())
        self.assertEqual((fields['model_number'], fields['firmware_version']), ('MC297', '2.0.4'))
        before = self.portable.read_bytes()
        self.assertFalse(self.enroll(self.snapshot(serial_number='', model='', firmware_version='')))
        self.assertEqual(self.portable.read_bytes(), before)

    def test_rockbox_never_enriches_and_conflicting_apple_details_preserve_record(self):
        self.minimal_file(model_number='MB029', unknown='keep')
        before = self.portable.read_bytes()
        self.assertFalse(self.enroll(usb_mode='rockbox'))
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            self.enroll()
        self.assertEqual(self.portable.read_bytes(), before)

    def test_duplicate_keys_and_other_identity_occupants_are_not_replaced(self):
        self.portable.parent.mkdir()
        for raw in (b'{"profile":"soundbox-ipod-identity-v1","firewire_guid":"'+GUID.encode()+
                    b'","firewire_guid":"'+OTHER.encode()+b'"}', b'{broken',
                    json.dumps(dict(profile='future-profile', firewire_guid=GUID)).encode(),
                    json.dumps(dict(profile='soundbox-ipod-identity-v1', firewire_guid=OTHER)).encode()):
            with self.subTest(raw=raw):
                self.portable.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, 'preserved'):
                    self.enroll()
                self.assertEqual(self.portable.read_bytes(), raw)

    def test_enrichment_rejects_concurrent_bytes_or_same_bytes_replacement(self):
        real_output = identity.staged_output
        for replace_inode in (False, True):
            self.minimal_file()
            before = self.portable.read_bytes()
            replacement = before if replace_inode else b'newer foreign occupant'
            @contextmanager
            def race(*args, **kwargs):
                with real_output(*args, **kwargs) as output:
                    if replace_inode:
                        other = self.portable.with_suffix('.replacement')
                        other.write_bytes(replacement)
                        other.replace(self.portable)
                    else:
                        self.portable.write_bytes(replacement)
                    yield output
            with mock.patch.object(identity, 'staged_output', race):
                with self.assertRaisesRegex(ValueError, 'changed'):
                    self.enroll()
            self.assertEqual(self.portable.read_bytes(), replacement)
            self.assertFalse(list(self.portable.parent.glob('*.sbpart')))

    def test_enrichment_lost_owner_before_publication_preserves_original(self):
        self.minimal_file()
        original = self.portable.read_bytes()
        current = [True]
        def guard():
            if not current[0]:
                raise RuntimeError('owner departed')
        real_output = identity.staged_output
        @contextmanager
        def depart(*args, **kwargs):
            with real_output(*args, **kwargs) as output:
                current[0] = False
                yield output
        with mock.patch.object(identity, 'staged_output', depart):
            with self.assertRaisesRegex(RuntimeError, 'owner departed'):
                self.enroll(revalidate=guard)
        self.assertEqual(self.portable.read_bytes(), original)

    def test_enrichment_late_owner_loss_leaves_complete_new_file_without_ack(self):
        self.minimal_file()
        current = [True]
        def guard():
            if not current[0]:
                raise RuntimeError('owner departed')
        original_replace = identity.os.replace
        def depart(*args, **kwargs):
            original_replace(*args, **kwargs)
            current[0] = False
        with mock.patch.object(identity.os, 'replace', depart):
            with self.assertRaises(PublicationOwnershipLost):
                self.enroll(revalidate=guard)
        fields = json.loads(self.portable.read_bytes())
        self.assertEqual((fields['firewire_guid'], fields['serial_number']), (GUID, 'GENERATED9ZU'))
        self.assertEqual(self.database.read_bytes(), signed_database())

    def test_enrichment_parent_replacement_preserves_both_original_and_foreign_file(self):
        self.minimal_file()
        original = self.portable.read_bytes()
        retired = self.target / '.previous-soundbox'
        real_output = identity.staged_output
        @contextmanager
        def replace_parent(*args, **kwargs):
            with real_output(*args, **kwargs) as output:
                self.portable.parent.rename(retired)
                self.portable.parent.mkdir()
                self.portable.write_bytes(b'foreign occupant')
                yield output
        with mock.patch.object(identity, 'staged_output', replace_parent):
            with self.assertRaisesRegex(ValueError, 'changed'):
                self.enroll()
        self.assertEqual((retired / self.portable.name).read_bytes(), original)
        self.assertEqual(self.portable.read_bytes(), b'foreign occupant')
        self.assertFalse(list(retired.glob('*.sbpart')))

    def test_enrichment_durability_failure_leaves_complete_record_and_reports_no_ack(self):
        import os
        import stat
        self.minimal_file()
        real_sync = os.fsync
        def directory_failure(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError('generated directory sync refusal')
            real_sync(fd)
        with mock.patch.object(identity.os, 'fsync', directory_failure):
            with self.assertRaises(PublicationOwnershipLost):
                self.enroll()
        fields = json.loads(self.portable.read_bytes())
        self.assertEqual((fields['firewire_guid'], fields['model_number']), (GUID, 'MC297'))
        self.assertEqual(self.database.read_bytes(), signed_database())

    def test_read_only_wrong_filesystem_conflict_and_unknown_hardware_do_not_enroll(self):
        for changes in ({'writable': False}, {'filesystem': 'exfat'}, {'identity_conflict': True},
                        {'usb_family': ''}, {'usb_family': 'not an iPod'}):
            with self.subTest(changes=changes):
                self.assertFalse(self.enroll(self.snapshot(**changes)))
                self.assertFalse(self.portable.exists())

    def test_observed_apple_hardware_is_saved_before_any_catalog_exists_but_grants_no_signing(self):
        snapshot = self.snapshot(stock_format=None)
        self.database.unlink()
        self.assertTrue(self.enroll(snapshot))
        fields = json.loads(self.portable.read_bytes())
        self.assertEqual(fields['provenance'], 'apple-usb-observation')
        self.assertEqual(fields['firewire_guid'], GUID)
        self.assertEqual(self.resolve(), '')
        self.database.write_bytes(signed_database(OTHER))
        self.assertEqual(self.resolve(), '')
        with self.assertRaisesRegex(ValueError, 'does not verify'):
            self.publish()
        self.database.write_bytes(signed_database())
        self.assertEqual(self.resolve(), GUID)

    def test_connection_enrollment_retains_complete_source_overlap_guard(self):
        with self.assertRaises((ValueError, RuntimeError)):
            self.enroll(sources=(self.database,))
        self.assertFalse(self.portable.exists())

    def test_connection_enrolls_without_export_and_preserves_unrelated_recovery(self):
        recovery = self.target / '.soundbox/stock-ipod-recovery'
        incomplete = recovery / 'old-interrupted-export'
        incomplete.mkdir(parents=True)
        pending = recovery / 'pending-retirement.json'
        pending.write_bytes(b'{"directories":{"missing":[1,2]}}')
        unknown = self.target / '.soundbox/dual-recovery/unknown/plan.json'
        unknown.parent.mkdir(parents=True)
        unknown.write_bytes(b'{broken')
        original = {path: path.read_bytes() for path in (pending, unknown, self.database)}
        self.assertTrue(self.enroll())
        self.assertEqual(self.resolve(), GUID)
        self.assertTrue(incomplete.is_dir())
        self.assertEqual({path: path.read_bytes() for path in original}, original)
        self.assertFalse(self.enroll())

    def test_connection_enrollment_does_not_open_or_follow_export_recovery(self):
        recovery = self.target / '.soundbox/dual-recovery'
        recovery.parent.mkdir(parents=True)
        recovery.symlink_to(self.root, target_is_directory=True)
        with mock.patch.object(identity.os, 'scandir', side_effect=AssertionError('Recovery was scanned')):
            self.assertTrue(self.enroll())
        self.assertTrue(recovery.is_symlink())
        self.assertEqual(self.resolve(), GUID)

    def test_lost_command_owner_cannot_publish_connection_identity(self):
        current = [True]
        real_output = identity.new_file_output
        def require_owner():
            if not current[0]:
                raise RuntimeError('Generated owner departure')
        @contextmanager
        def depart_during_stage(*args, **kwargs):
            with real_output(*args, **kwargs) as publication:
                current[0] = False
                yield publication
        with mock.patch.object(identity, 'new_file_output', depart_during_stage):
            with self.assertRaisesRegex(RuntimeError, 'owner departure'):
                self.enroll(revalidate=require_owner)
        self.assertFalse(self.portable.exists())

    def test_owner_departure_after_publication_retains_uncertain_evidence_without_acknowledgement(self):
        from soundbox import device_staging
        current = [True]
        real_rename = device_staging._rename_new
        def require_owner():
            if not current[0]:
                raise RuntimeError('Generated owner departure')
        def depart_after_rename(*args):
            real_rename(*args)
            current[0] = False
        with mock.patch.object(device_staging, '_rename_new', depart_after_rename):
            with self.assertRaises(device_staging.PublicationOwnershipLost) as caught:
                self.enroll(revalidate=require_owner)
        self.assertEqual(caught.exception.recovery_status, 'recovery required')
        self.assertTrue(self.portable.is_file())
        self.assertEqual(json.loads(self.portable.read_bytes())['firewire_guid'], GUID)


class ConnectedIdentityWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_actual_soundbox_connection_worker_creates_absent_file_from_verified_apple_snapshot(self):
        self._actual_connection()

    def test_actual_apple_connection_worker_enriches_existing_identity_without_export(self):
        self._actual_connection(existing_identity=True)

    def test_actual_connection_saves_hardware_id_before_missing_catalog_failure(self):
        self._actual_connection(missing_catalog=True)

    def test_startup_library_publication_during_identity_rename_still_acknowledges_the_file(self):
        self._actual_connection(refresh_library=True)

    def test_successor_source_overlap_is_refused_before_identity_publication(self):
        self._actual_connection(overlapping_source=True)

    def test_successor_device_command_cannot_acknowledge_an_older_identity_publication(self):
        self._actual_connection(stale_command=True)

    def _actual_connection(self, *, missing_catalog=False, refresh_library=False, overlapping_source=False,
                           stale_command=False, existing_identity=False):
        from desktop.app import MainWindow
        from desktop.devices import DeviceFacts
        from PySide6.QtTest import QTest
        from soundbox.device_operations import DeviceSessionIdentity
        from soundbox.device_profile import inspect_device
        from tests import test_device_navigation_publication as navigation
        from tests import test_stock_ipod_signing as signing
        fixture = signing.ClassicSigningTests('test_actual_guid_must_authenticate_full_primary_and_secondary_signatures')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        desktop = navigation.DeviceNavigationPublication('test_sidebar_playlist_click_and_keyboard_still_navigate')
        desktop.setUp()
        self.addCleanup(desktop.doCleanups)
        window = desktop.window
        window.lib = None
        window._sync_playlists = lambda: ()
        window.stock_art_cache = fixture.fixture.stock_art
        target = fixture.fixture.target
        device = str(target)
        profile = inspect_device(target, 'msdos', firewire_guid=GUID)
        row = target.stat()
        window._device_profiles[device] = profile
        window._device_mount_tokens[device] = row.st_dev
        window._device_coordinator.observe(DeviceSessionIdentity(device, row.st_dev))
        owner = window._native_device_exports().get(device)
        facts = DeviceFacts(volume_uuid='generated-classic', writable=True,
            filesystem_name='MS-DOS FAT32', protocol='USB', device_identifier='generated-disk',
            usb_serial=GUID, firewire_guid=GUID, usb_family='iPod Classic',
            usb_mode='apple',
            hardware_serial='GENERATED9ZU', firmware_version='2.0.4')
        portable = target / identity.IDENTITY_PATH
        incomplete = target / '.soundbox/stock-ipod-recovery/interrupted-without-plan'
        incomplete.mkdir(parents=True)
        before = fixture.db.read_bytes()
        if missing_catalog:
            fixture.db.unlink()
        self.assertFalse(portable.exists())
        if existing_identity:
            portable.write_text(json.dumps(dict(profile='soundbox-ipod-identity-v1', firewire_guid=GUID)))
        with ExitStack() as contexts:
            contexts.enter_context(mock.patch('desktop.app.device_facts', return_value=facts))
            warning = contexts.enter_context(mock.patch('desktop.app.LOG.warning'))
            info = contexts.enter_context(mock.patch('desktop.app.LOG.info'))
            if refresh_library or overlapping_source or stale_command:
                from soundbox.library import Library
                from soundbox import device_staging
                source = target / 'source.xml' if overlapping_source else target.parent / 'replacement-library/source.xml'
                replacement = Library({}, [], source, source_kind='xml', source_library_id='generated')
                if refresh_library or stale_command:
                    original_rename = device_staging._rename_new
                    def publish_library_after_rename(*args):
                        original_rename(*args)
                        if args[-1] == identity.IDENTITY_PATH.name:
                            if refresh_library:
                                window.lib = replacement
                            if stale_command:
                                from soundbox.device_operations import DeviceCommand
                                active = owner._device_coordinator.active
                                active.command = DeviceCommand(active.command.target, 'successor-inspect', domain='ipod')
                    contexts.enter_context(mock.patch.object(device_staging, '_rename_new', publish_library_after_rename))
                else:
                    original_output = identity.new_file_output
                    @contextmanager
                    def publish_source_before_rename(*args, **kwargs):
                        with original_output(*args, **kwargs) as publication:
                            window.lib = replacement
                            yield publication
                    contexts.enter_context(mock.patch.object(identity, 'new_file_output', publish_source_before_rename))
            MainWindow._read_stock_device_view(window, device, profile)
            worker = owner._stock_view_worker
            self.assertIsNotNone(worker)
            self.assertIsNone(window._stock_view_worker)
            self.assertTrue(worker.wait(5000))
            if missing_catalog or stale_command:
                self.assertIsInstance(worker.result, Exception)
                if stale_command:
                    self.assertEqual(worker.result.recovery_status, 'recovery required')
                    owner._device_coordinator.active.command = worker.device_command
            elif not overlapping_source:
                self.assertNotIsInstance(worker.result, Exception)
            if overlapping_source:
                self.assertFalse(portable.exists())
                self.assertTrue(any('overlaps source library' in str(call) for call in warning.mock_calls))
            else:
                self.assertTrue(portable.is_file())
            creation_event = any('identity saved from connected Apple USB observation' in str(call) for call in info.mock_calls)
            self.assertEqual(creation_event, not (overlapping_source or stale_command))
            self.app.processEvents()
            for _ in range(500):
                if owner._stock_view_worker is None:
                    break
                QTest.qWait(1)
            self.assertIsNone(owner._stock_view_worker)
            self.assertEqual(owner.tasks.pending, 0)
            self.assertFalse(window._device_coordinator.owned(device))
        if overlapping_source:
            self.assertEqual(fixture.db.read_bytes(), before)
            return
        self.assertEqual(json.loads(portable.read_bytes())['firewire_guid'], GUID)
        if existing_identity:
            fields = json.loads(portable.read_bytes())
            self.assertEqual((fields['model_number'], fields['serial_number'], fields['firmware_version']),
                             ('MC297', 'GENERATED9ZU', '2.0.4'))
        if missing_catalog:
            self.assertFalse(fixture.db.exists())
        else:
            self.assertEqual(fixture.db.read_bytes(), before)
        self.assertTrue(incomplete.is_dir())
        self.assertFalse((incomplete / 'plan.json').exists())


class PortableDualExport(unittest.TestCase):
    def setUp(self):
        from tests import test_dual_ipod as fixtures
        self.fixture = fixtures.DualIpodSyncTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.database = self.fixture.ipod / 'iPod_Control/iTunes/iTunesDB'
        raw = bytearray(self.database.read_bytes())
        struct.pack_into('<I', raw, 0x10, 117)
        self.database.write_bytes(sign_stock_database(bytes(raw), StockSigningContext(
            bytes.fromhex(GUID), bytes(range(16)), bytes(range(12)))))

    def plan(self, guid=GUID):
        from soundbox.dual_ipod import plan_dual_ipod_sync
        fixture = self.fixture
        return plan_dual_ipod_sync(fixture.library, [fixture.playlist], fixture.ipod,
            model_number='MC297', filesystem='msdos', usb_family='iPod Classic',
            firewire_guid=guid, rockbox_media_cache=fixture.media_cache,
            rockbox_art_cache=fixture.rockbox_art_cache, art_cache=fixture.art_cache,
            stock_art_cache=fixture.stock_art_cache, stock_shadow_store=fixture.stock_shadow_store,
            identity_key='generated-classic-dual')

    def test_one_signed_dual_export_keeps_stock_subset_and_full_rockbox_playlist(self):
        from soundbox.dual_ipod import commit_dual_ipod_sync
        from clickwheel.ipod import parse_itunesdb, get_ipod_tracks
        import io
        fixture = self.fixture
        before_sources = {path: path.read_bytes() for path in (fixture.safe, fixture.unsafe)}
        portable = fixture.ipod / identity.IDENTITY_PATH
        plan = self.plan()
        self.assertEqual((plan.stock_safe_sources, plan.rockbox_only_sources), (1, 1))
        self.assertFalse(portable.exists())
        result = commit_dual_ipod_sync(plan)
        self.assertFalse(result.cleanup_failures)
        tracks = get_ipod_tracks(parse_itunesdb(io.BytesIO(self.database.read_bytes())))
        self.assertEqual(len(tracks), 1)
        playlist = fixture.ipod / plan.playlists[0].relative_path
        text = playlist.read_text()
        self.assertIn('/iPod_Control/Music/', text)
        self.assertIn('/Music/Fixture/Unsafe 24/', text)
        self.assertEqual(identity.resolve_stock_signing_identity(fixture.ipod,
            preferences_path=fixture.base / 'absent-preferences'), GUID)
        for path, before in before_sources.items():
            self.assertEqual(path.read_bytes(), before)

    def test_wrong_portable_candidate_fails_planning_before_any_device_write(self):
        from soundbox.stock_ipod import StockIpodError
        fixture = self.fixture
        before = {str(path.relative_to(fixture.ipod)): path.read_bytes()
                  for path in fixture.ipod.rglob('*') if path.is_file()}
        with self.assertRaises(StockIpodError):
            self.plan(OTHER)
        after = {str(path.relative_to(fixture.ipod)): path.read_bytes()
                 for path in fixture.ipod.rglob('*') if path.is_file()}
        self.assertEqual(after, before)


if __name__ == '__main__':
    unittest.main()

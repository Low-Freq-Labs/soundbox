"""Independent generated-source native permission namespace/admission checks.

Opaque files prove repository mechanics only. Encrypted fixtures exercise the
real copied-source observer; a substituted synthetic schema is explicitly not
native qualification, native SQL acceptance or a transferred personal grant.
"""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import unittest
from unittest import mock
from types import SimpleNamespace

from soundbox import native_permission_admission as admission
from soundbox import native_permission_catalog as catalog
from soundbox import native_permission_repository as repository
from soundbox import state_io
from soundbox import media_conversion_store as conversion
from soundbox import rekordbox_analysis_store as wav
from soundbox import rekordbox_cbr_analysis_store as cbr
from soundbox import rekordbox_locator_store as locator
from soundbox import rekordbox_metadata_store as metadata
from soundbox import rekordbox_registration_store as registration
from soundbox import rekordbox_removal_store as removal
from soundbox import rekordbox_tag_definitions as definitions
from soundbox import rekordbox_tag_order as order
from soundbox import rekordbox_tag_rename as rename
from soundbox import rekordbox_tags as tags
from soundbox.rekordbox_cue_store import CueLibraryAuthority, load_cue_authority
from soundbox.rekordbox_grid_store import GridLibraryAuthority, load_grid_authority
from soundbox.rekordbox_playlist_store import PlaylistAuthority, load_authority as load_playlist_authority
from soundbox.rekordbox_write import WriteProofError
from soundbox.state_repository import StateChangedError, StateRepository
from tests import test_metadata_permission_repository as repository_fixture
from tests import test_metadata_save_admission as encrypted_fixture


class InterruptedPublication(BaseException):
    pass


class NativeDomainRepository(unittest.TestCase):
    def setUp(self):
        self.case = repository_fixture.MetadataPermissionRepository()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.data = self.case.data
        self.area = self.case.area
        self.source = self.case.source_a

    def authority(self, source=None, domain='cues'):
        common = dict(database=str(source or self.source), library_id='generated-DBID',
                      schema_sha256=catalog.SCHEMA_SHA256, accepted=True)
        if domain == 'grid':
            return GridLibraryAuthority(**common, manual_bpm_accepted=False)
        if domain == 'playlists':
            return PlaylistAuthority(**common, pilot_playlist_ids=('playlist-only',))
        return CueLibraryAuthority(**common)

    def capture(self, authority, domain='cues', data=None):
        return repository.capture_slot(data or self.data, authority.database, authority.library_id, domain)

    def publish(self, authority, domain='cues', *, data=None, area=None, guard=None):
        slot = self.capture(authority, domain, data)
        self.assertEqual(repository.publish_slots((slot,), (authority,), area=area or self.area,
                         guard=guard or (lambda: None)), (authority,))
        return self.capture(authority, domain, data)

    def legacy(self, authority, domain='cues'):
        path = self.data / catalog.domain_definition(domain)[0]
        path.write_bytes(catalog.encode_authority(domain, authority) + b'\n')
        path.chmod(0o600)
        return path

    def load(self, authority, domain='cues', data=None):
        return repository.authority_from_slot(self.capture(authority, domain, data))

    def test_unicode_user_roots_and_a_b_a_preserve_independently_bound_bytes(self):
        a, b = self.authority(), self.authority(self.case.source_b)
        original_source = {p: p.read_bytes() for p in (self.source, self.case.source_b)}
        first = self.publish(a)
        retained = first.payload.raw, first.descriptor.raw
        second = self.publish(b)
        self.assertNotEqual(first.payload.path.parent, second.payload.path.parent)
        for selected in (a, b, a):
            self.assertEqual(self.load(selected), selected)
        self.assertEqual((first.payload.path.read_bytes(), first.descriptor.path.read_bytes()), retained)
        other = self.case.root / 'Blair 音楽' / 'Library' / 'Application Support' / 'Soundbox'
        other.mkdir(parents=True)
        self.assertIsNone(self.load(a, data=other))
        self.publish(a, data=other, area=state_io.StateArea(other))
        self.assertEqual(self.load(a, data=other), a)
        self.assertIsNone(self.load(b, data=other))
        first.payload.path.unlink()
        self.assertIsNone(self.load(a))
        self.assertEqual(self.load(a, data=other), a)
        self.assertEqual(self.load(b), b)
        self.assertEqual(second.payload.path.read_bytes(), second.payload.raw)
        self.assertEqual({p: p.read_bytes() for p in original_source}, original_source)
        self.case.assert_state_unchanged()

    def test_foreign_legacy_is_preserved_and_original_loaders_select_only_own_scope(self):
        a, b = self.authority(), self.authority(self.case.source_b)
        legacy = self.legacy(a)
        retained = legacy.read_bytes()
        self.assertEqual(repository.slot_state(self.capture(b)), 'other-library')
        self.publish(b)
        self.assertEqual(load_cue_authority(legacy, Path(a.database), a.library_id), a)
        self.assertEqual(load_cue_authority(legacy, Path(b.database), b.library_id), b)
        self.assertEqual(legacy.read_bytes(), retained)
        self.case.assert_state_unchanged()

    def test_existing_narrow_grid_and_playlist_legacy_are_not_promoted(self):
        for domain, loader in (('grid', load_grid_authority), ('playlists', load_playlist_authority)):
            with self.subTest(domain=domain):
                authority = self.authority(domain=domain)
                legacy = self.legacy(authority, domain)
                before = legacy.read_bytes()
                self.assertEqual(loader(legacy, self.source, authority.library_id), authority)
                self.assertEqual(self.load(authority, domain), authority)
                self.assertEqual(catalog.authority_capabilities(domain, authority),
                    ('constant-grid-corrections',) if domain == 'grid' else ('ordinary-crud-membership',))
                with self.assertRaises(WriteProofError):
                    self.publish(authority, domain)
                self.assertEqual(legacy.read_bytes(), before)
                self.assertFalse(self.capture(authority, domain).scoped_precedence)
                if domain == 'grid':
                    self.assertFalse(authority.bind('1', 'e9d9b7a1-93b1-4e91-a9df-810d5dbbb031').manual_bpm_accepted)
                else:
                    self.assertEqual(authority.pilot_playlist_ids, ('playlist-only',))

    def test_scoped_disabled_incomplete_malformed_and_unknown_entry_never_fall_back(self):
        for kind in ('disabled', 'missing-authority', 'missing-descriptor', 'malformed', 'extra-entry'):
            with self.subTest(kind=kind):
                authority = self.authority(self.case.make_source(kind))
                slot = self.publish(authority)
                legacy = self.legacy(authority)
                legacy_bytes = legacy.read_bytes()
                if kind == 'disabled':
                    body = json.loads(slot.payload.raw)
                    body['accepted'] = False
                    slot.payload.path.write_text(json.dumps(body))
                elif kind == 'missing-authority':
                    slot.payload.path.unlink()
                elif kind == 'missing-descriptor':
                    slot.descriptor.path.unlink()
                elif kind == 'malformed':
                    slot.payload.path.write_bytes(b'{broken')
                else:
                    slot.payload.path.with_name('foreign.json').write_bytes(b'preserve foreign')
                before = {p.name: p.read_bytes() for p in slot.payload.path.parent.iterdir()}
                self.assertTrue(self.capture(authority).scoped_precedence)
                self.assertIsNone(self.load(authority))
                self.assertIsNone(load_cue_authority(legacy, Path(authority.database), authority.library_id))
                with self.assertRaises(WriteProofError):
                    self.publish(authority)
                self.assertEqual({p.name: p.read_bytes() for p in slot.payload.path.parent.iterdir()}, before)
                self.assertEqual(legacy.read_bytes(), legacy_bytes)

    def test_descriptor_exact_types_payload_digest_and_catalog_binding(self):
        authority = self.authority()
        slot = self.publish(authority)
        original = slot.descriptor.raw
        body = json.loads(original)
        mutations = (
            ('source_identity', [float(v) for v in body['source_identity']]),
            ('parent_identity', [float(v) for v in body['parent_identity']]),
            ('payload_sha256', '0' * 64), ('qualification_sha256', '0' * 64),
            ('schema_sha256', '0' * 64), ('domain', 'grid'),
            ('capabilities', []), ('unrecognized', True),
        )
        self.assertEqual(body['payload_sha256'], hashlib.sha256(slot.payload.raw).hexdigest())
        for field, value in mutations:
            with self.subTest(field=field):
                slot.descriptor.path.write_text(json.dumps({**body, field: value}))
                self.assertIsNone(self.load(authority))
                self.assertEqual(slot.payload.path.read_bytes(), slot.payload.raw)
        slot.descriptor.path.write_bytes(original)
        self.assertEqual(self.load(authority), authority)

    def test_source_inode_and_parent_binding_reject_identical_copy_and_redirect(self):
        authority = self.authority()
        self.publish(authority)
        retained = self.source.with_name('original-master.db')
        raw = self.source.read_bytes()
        self.source.rename(retained)
        self.source.write_bytes(raw)
        self.assertIsNone(self.load(authority))
        self.source.unlink()
        retained.rename(self.source)
        self.assertEqual(self.load(authority), authority)
        parent = self.source.parent
        old_parent = parent.with_name('old-parent')
        parent.rename(old_parent)
        parent.mkdir()
        old_parent.joinpath('master.db').rename(self.source)
        self.assertIsNone(self.load(authority))
        self.source.unlink()
        self.source.symlink_to(old_parent / 'another.db')
        self.assertIsNone(self.load(authority))

    def test_captured_slot_and_final_guard_races_preserve_foreign_occupants(self):
        for boundary in ('before-publish', 'final-guard'):
            with self.subTest(boundary=boundary):
                authority = self.authority(self.case.make_source(boundary))
                slot = self.capture(authority)
                foreign = b'foreign bytes must survive'
                calls = []
                def guard():
                    calls.append(True)
                    if boundary == 'final-guard' and len(calls) == 2:
                        slot.payload.path.write_bytes(foreign)
                if boundary == 'before-publish':
                    legacy = self.legacy(self.authority(self.case.source_b))
                    foreign = legacy.read_bytes()
                with self.assertRaises(WriteProofError):
                    repository.publish_slots((slot,), (authority,), area=self.area, guard=guard)
                if boundary == 'before-publish':
                    self.assertEqual(legacy.read_bytes(), foreign)
                else:
                    self.assertEqual(slot.payload.path.read_bytes(), foreign)
                    self.assertFalse(slot.descriptor.path.exists())
        self.case.assert_state_unchanged()

    def test_full_disk_keeps_permanent_incomplete_marker_and_no_legacy_resurrection(self):
        authority = self.authority()
        atomic = state_io.atomic_bytes
        def full_disk(path, value):
            if path.name == 'new-0':
                raise OSError('generated full disk')
            return atomic(path, value)
        with mock.patch.object(state_io, 'atomic_bytes', side_effect=full_disk), self.assertRaises(OSError):
            self.publish(authority)
        slot = self.capture(authority)
        self.assertTrue(slot.scoped_precedence)
        self.assertEqual(repository.slot_state(slot), 'incomplete')
        self.assertFalse(self.area.journal.exists())
        self.legacy(authority)
        self.assertIsNone(self.load(authority))
        with self.assertRaises(WriteProofError):
            self.publish(authority)
        self.case.assert_state_unchanged()

    def test_real_statearea_interruption_recovers_without_restoring_legacy_grant(self):
        authority = self.authority()
        real_replace = state_io.os.replace
        def interrupt(source, destination):
            result = real_replace(source, destination)
            if Path(source).name == 'new-0':
                raise InterruptedPublication()
            return result
        with mock.patch.object(state_io.os, 'replace', side_effect=interrupt), \
                self.assertRaises(InterruptedPublication):
            self.publish(authority)
        self.assertTrue(self.area.journal.exists())
        self.assertIsNone(self.load(authority))
        with self.assertRaises(WriteProofError):
            self.publish(authority)
        state_io.StateArea(self.data)
        self.assertFalse(self.area.journal.exists())
        self.assertFalse(self.area.retired.exists())
        self.assertEqual(repository.slot_state(self.capture(authority)), 'incomplete')
        self.legacy(authority)
        self.assertIsNone(self.load(authority))
        self.case.assert_state_unchanged()

    def test_postpublication_guard_failure_keeps_honest_complete_grant(self):
        authority = self.authority()
        calls = []
        def guard():
            calls.append(True)
            if len(calls) == 3:
                raise WriteProofError('generated stale owner after durable publication')
        with self.assertRaises(WriteProofError):
            self.publish(authority, guard=guard)
        self.assertEqual(self.load(authority), authority)
        self.assertFalse(self.area.journal.exists())
        self.case.assert_state_unchanged()

    def test_repository_never_connects_source_or_constructs_live_statearea(self):
        authority = self.authority()
        with mock.patch('soundbox.rekordbox_write._connect',
                        side_effect=AssertionError('repository opened native SQL')), \
                mock.patch.object(state_io, 'StateArea', side_effect=AssertionError('repository recovered live state')):
            slot = self.publish(authority)
        self.assertEqual(slot.payload.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(slot.descriptor.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.load(authority), authority)
        self.case.assert_state_unchanged()

    def test_mixed_publication_refused_before_creating_any_slot(self):
        cues = self.authority()
        common = dict(database=cues.database, library_id=cues.library_id, schema_sha256=cues.schema_sha256)
        for domain, old in (
            ('conversion', conversion.ConversionAuthority(**common, accepted=True, accepted_reference_sha256='a' * 64)),
            ('locator', locator.LocatorAuthority(**common, authorization_sha256='b' * 64, track_ids=('1',))),
        ):
            with self.subTest(domain=domain):
                slots = (self.capture(cues), self.capture(old, domain))
                with self.assertRaisesRegex(WriteProofError, 'retired'):
                    repository.publish_slots(slots, (cues, old), area=self.area, guard=lambda: None)
                self.assertFalse((self.data / repository.NAMESPACE).exists())
        self.case.assert_state_unchanged()

    def test_all_fifteen_original_authority_wires_and_narrow_flags_survive_scoped_loaders(self):
        common = dict(database=str(self.source), library_id='generated-DBID',
                      schema_sha256=catalog.SCHEMA_SHA256)
        accepted = dict(common, accepted=True)
        reference = dict(accepted, accepted_reference_sha256='a' * 64)
        expected = {
            'cues': (CueLibraryAuthority(**accepted), load_cue_authority),
            'grid': (GridLibraryAuthority(**accepted), load_grid_authority),
            'tags': (tags.TagWriteAuthority(**common, pilot_track_id='1', pilot_tag_id='2'),
                     tags.load_authority),
            'tag-create': (definitions.TagDefinitionAuthority(**accepted,
                protocol_profile=definitions.NATIVE_CREATE_PROFILE.profile), definitions.load_authority),
            'tag-delete': (definitions.TagDeletionAuthority(**accepted,
                protocol_profile=definitions.NATIVE_HISTORY_DELETE_PROFILE.profile), definitions.load_deletion_authority),
            'tag-rename': (rename.TagRenameAuthority(**accepted,
                protocol_profile=rename.NATIVE_RENAME_PROFILE.profile), rename.load_authority),
            'tag-order': (order.TagOrderAuthority(**accepted,
                protocol_profile=order.HISTORICAL_ORDER_PROFILE.profile), order.load_authority),
            'playlists': (PlaylistAuthority(**accepted, pilot_playlist_ids=('only-this-list',)), load_playlist_authority),
            'registration': (registration.RegistrationAuthority(**reference, file_types=(1,)), registration.load_authority),
            'wav-analysis': (wav.AnalysisAuthority(**reference), wav.load_authority),
            'cbr-analysis': (cbr.CBRAnalysisAuthority(**reference), cbr.load_authority),
            'conversion': (conversion.ConversionAuthority(**reference), conversion.load_authority),
            'locator': (locator.LocatorAuthority(**common, authorization_sha256='b' * 64, track_ids=('1',)),
                        locator.load_authority),
            'metadata': (metadata.MetadataAuthority(**accepted, profile=metadata.ALBUM_PROFILE), metadata.load_authority),
            'removal': (removal.RemovalAuthority(**reference), removal.load_authority),
        }
        historical = {'conversion', 'locator'}
        self.assertEqual(set(catalog.DOMAINS), set(expected) - historical)
        for domain, (authority, loader) in expected.items():
            with self.subTest(domain=domain):
                raw = catalog.encode_authority(domain, authority)
                self.assertEqual(catalog.decode_authority(domain, raw), authority)
                if domain in historical:
                    from desktop.native_permissions import has_legacy_authority
                    # Read both original wire formats without issuing a grant.
                    legacy = self.legacy(authority, domain)
                    self.assertEqual(loader(legacy, self.source, authority.library_id), authority)
                    slot = self.capture(authority, domain)
                    for directory in (item.path for item in slot.directories[1:]):
                        directory.mkdir(mode=0o700, exist_ok=True)
                    slot.payload.path.write_bytes(raw)
                    slot.descriptor.path.write_bytes(catalog._encode(repository._scope_value(slot, authority, raw)))
                    for path in (slot.payload.path, slot.descriptor.path):
                        path.chmod(0o600)
                    self.assertEqual(loader(legacy, self.source, authority.library_id), authority)
                    self.assertEqual(self.capture(authority, domain).payload.raw, raw)
                    lib = SimpleNamespace(source=self.source, source_library_id=authority.library_id)
                    self.assertFalse(has_legacy_authority(SimpleNamespace(data_root=self.data), lib, domain))
                    self.assertEqual(legacy.read_bytes(), raw + b'\n')
                    continue
                slot = self.publish(authority, domain)
                legacy_path = self.data / catalog.domain_definition(domain)[0]
                self.assertFalse(legacy_path.exists())
                self.assertEqual(loader(legacy_path, self.source, authority.library_id), authority)
                self.assertEqual(slot.payload.raw, raw)
                self.assertEqual(self.load(authority, domain), authority)
        self.case.assert_state_unchanged()


class NativeDomainAdmission(unittest.TestCase):
    def setUp(self):
        self.case = encrypted_fixture.MetadataSaveAdmission()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def observe(self, domains=('metadata',), **kwargs):
        return admission.observe_native_permissions(self.case.data, self.case.source, 'fixture-A',
            domains, guard=kwargs.pop('guard', self.case.guard), **kwargs)

    def prepare(self, domains=('metadata',), **kwargs):
        return admission.prepare_native_permissions(self.case.data, self.case.source, 'fixture-A',
            domains, area=self.case.area, guard=kwargs.pop('guard', self.case.guard), **kwargs)

    def qualification(self):
        # The real fixture schema is NOT the released native schema. Substitute
        # only that expected digest while retaining actual observation/owners.
        return mock.patch.object(catalog, 'SCHEMA_SHA256', self.case.synthetic_schema)

    def inventory(self):
        return {str(p.relative_to(self.case.data)): p.read_bytes()
                for p in self.case.data.rglob('*') if p.is_file()}

    def test_real_encrypted_observation_has_no_publication_or_source_mutation(self):
        before = self.inventory()
        with self.qualification(), mock.patch.object(repository, 'publish_slots',
                side_effect=AssertionError('observation attempted publication')):
            candidate = self.observe()
        self.assertEqual(candidate.facts.database, str(self.case.source))
        self.assertEqual(candidate.facts.library_id, 'fixture-A')
        self.assertEqual(candidate.facts.schema_sha256, self.case.synthetic_schema)
        self.assertEqual(tuple(item.domain for item in candidate.domains), ('metadata',))
        self.assertEqual(self.inventory(), before)
        self.assertFalse(list(self.case.data.rglob('authority.json')))
        self.case.assert_unchanged()

    def test_fresh_intent_binds_only_requested_domain_and_reuses_exact_existing_record(self):
        with self.qualification():
            candidate = self.observe()
            authority, = self.prepare(expected_candidate=candidate)
            self.assertEqual((authority.database, authority.library_id, authority.schema_sha256),
                (str(self.case.source), 'fixture-A', self.case.synthetic_schema))
            slot = repository.capture_slot(self.case.data, str(self.case.source), 'fixture-A', 'metadata')
            self.assertEqual(repository.authority_from_slot(slot), authority)
            self.assertEqual({p.parent.name for p in self.case.data.rglob('authority.json')}, {'metadata'})
            before = self.inventory()
            self.assertEqual(self.prepare(), (authority,))
            self.assertEqual(self.inventory(), before)
        self.case.assert_unchanged()

    def test_unknown_duplicate_or_empty_domain_selection_refuses_without_publication(self):
        for domains in ((), ('metadata', 'metadata'), ('not-a-domain',), 'metadata'):
            with self.subTest(domains=domains), self.assertRaises(WriteProofError):
                self.observe(domains)
        self.assertFalse(list(self.case.data.rglob('authority.json')))
        self.case.assert_unchanged()

    def test_unqualified_schema_and_unsupported_installed_version_refuse(self):
        with self.assertRaises(WriteProofError):
            self.prepare()
        facts = self.case.applications / 'rekordbox 6/rekordbox.app/Contents/Info.plist'
        import plistlib
        facts.write_bytes(plistlib.dumps({'CFBundleShortVersionString': '7.0.0'}))
        with self.qualification(), self.assertRaises(WriteProofError):
            self.prepare()
        self.assertFalse(list(self.case.data.rglob('authority.json')))
        self.case.assert_unchanged()

    def test_changed_reviewed_candidate_refuses_before_any_grant(self):
        with self.qualification():
            candidate = self.observe()
            changed = replace(candidate, facts=replace(candidate.facts, library_id='foreign-library'))
            with self.assertRaises(WriteProofError):
                self.prepare(expected_candidate=changed)
        self.assertFalse(list(self.case.data.rglob('authority.json')))
        self.case.assert_unchanged()

    def test_cached_presentation_refresh_performs_no_source_or_installation_reads(self):
        with self.qualification():
            observed = self.observe()
            with mock.patch.object(admission, 'metadata_source_owner',
                    side_effect=AssertionError('cached refresh opened source owner')), \
                    mock.patch.object(repository.files, '_source_binding',
                    side_effect=AssertionError('cached refresh statted native source')):
                refreshed = admission.refresh_native_permissions(self.case.data, observed)
                self.assertEqual(refreshed, observed)
                self.assertEqual(refreshed.for_domains(('metadata',)), refreshed)
        self.case.assert_unchanged()

    def test_existing_narrow_grants_remain_exact_without_new_catalog_capabilities(self):
        common = dict(database=str(self.case.source), library_id='fixture-A',
                      schema_sha256=self.case.synthetic_schema, accepted=True)
        grid = GridLibraryAuthority(**common, manual_bpm_accepted=False)
        playlists = PlaylistAuthority(**common, pilot_playlist_ids=('one-list-only',))
        for domain, authority in (('grid', grid), ('playlists', playlists)):
            path = self.case.data / catalog.domain_definition(domain)[0]
            path.write_bytes(catalog.encode_authority(domain, authority))
        before = self.inventory()
        with self.qualification(), mock.patch.object(repository, 'publish_slots',
                side_effect=AssertionError('existing grant was promoted')):
            candidate = self.observe(('grid', 'playlists'))
            self.assertEqual(candidate.support_for('grid').capabilities, ('constant-grid-corrections',))
            self.assertEqual(candidate.support_for('playlists').capabilities, ('ordinary-crud-membership',))
            self.assertEqual(self.prepare(('grid', 'playlists')), (grid, playlists))
        self.assertEqual(self.inventory(), before)
        self.case.assert_unchanged()

    def test_slot_change_after_observation_and_disabled_scope_never_publish(self):
        with self.qualification():
            candidate = self.observe()
            authority, = self.prepare()
            before = self.inventory()
            with self.assertRaises(WriteProofError):
                self.prepare(expected_candidate=candidate)
            self.assertEqual(self.inventory(), before)
            slot = repository.capture_slot(self.case.data, str(self.case.source), 'fixture-A', 'metadata')
            body = json.loads(slot.payload.raw)
            body['accepted'] = False
            slot.payload.path.write_text(json.dumps(body))
            legacy = self.case.data / catalog.domain_definition('metadata')[0]
            legacy.write_bytes(catalog.encode_authority('metadata', authority))
            disabled = self.inventory()
            self.assertEqual(self.observe().support_for('metadata').state, 'disabled')
            with self.assertRaises(WriteProofError):
                self.prepare()
            self.assertEqual(self.inventory(), disabled)
        self.case.assert_unchanged()

    def test_existing_wrong_schema_is_refused_without_replacing_legacy_bytes(self):
        authority = CueLibraryAuthority(str(self.case.source), 'fixture-A', '0' * 64, True)
        path = self.case.data / catalog.domain_definition('cues')[0]
        path.write_bytes(catalog.encode_authority('cues', authority))
        before = self.inventory()
        with self.qualification(), self.assertRaises(WriteProofError):
            self.prepare(('cues',))
        self.assertEqual(self.inventory(), before)
        self.case.assert_unchanged()

    def test_actual_source_replacement_before_publisher_fresh_guard_issues_nothing(self):
        source = self.case.source
        retained = source.with_name('retained-original.db')
        original = source.read_bytes()
        def replace_before_publication(_slots, _authorities, *, area, guard):
            self.assertIs(area, self.case.area)
            source.rename(retained)
            source.write_bytes(original)
            guard()
            self.fail('physical source replacement escaped the fresh publication guard')
        with self.qualification(), mock.patch.object(repository, 'publish_slots',
                side_effect=replace_before_publication), self.assertRaises(WriteProofError):
            self.prepare()
        self.assertFalse(list(self.case.data.rglob('authority.json')))
        self.assertEqual(source.read_bytes(), original)
        source.unlink()
        retained.rename(source)
        self.case.assert_unchanged()

    def test_all_active_domains_bind_only_own_authority(self):
        with self.qualification():
            observed = self.observe(catalog.DOMAINS)
            self.assertTrue(all(item.state == 'absent' for item in observed.domains))
            self.assertTrue(all(catalog.qualification_for(domain).available for domain in catalog.DOMAINS))
            for domain in catalog.DOMAINS:
                with self.subTest(domain=domain):
                    before = self.inventory()
                    authority, = self.prepare((domain,))
                    self.assertEqual((authority.database, authority.library_id, authority.schema_sha256,
                                      authority.application_version),
                        (str(self.case.source), 'fixture-A', self.case.synthetic_schema, catalog.APPLICATION_VERSION))
                    slot = repository.capture_slot(self.case.data, str(self.case.source), 'fixture-A', domain)
                    self.assertEqual(repository.authority_from_slot(slot), authority)
                    for name, raw in before.items():
                        self.assertEqual((self.case.data / name).read_bytes(), raw)
            self.assertEqual({p.parent.name for p in self.case.data.rglob('authority.json')}, set(catalog.DOMAINS))
        self.case.assert_unchanged()

    def test_retired_domains_refused_before_source_or_partial_publication(self):
        before = self.inventory()
        with self.qualification():
            candidate = self.observe(('cues',))
            facts = candidate.facts
            for domain in ('conversion', 'locator'):
                with self.subTest(domain=domain):
                    with self.assertRaisesRegex(WriteProofError, 'retired'):
                        catalog.issue_authority(domain, facts, observed_version=catalog.APPLICATION_VERSION)
                    stale = replace(candidate, domains=(replace(candidate.domains[0], domain=domain),))
                    with self.assertRaisesRegex(WriteProofError, 'retired'):
                        admission.refresh_native_permissions(self.case.data, stale)
                    with mock.patch.object(admission, 'metadata_source_owner') as owner:
                        for call in (self.observe, self.prepare):
                            with self.assertRaisesRegex(WriteProofError, 'retired'):
                                call(('cues', domain))
                        owner.assert_not_called()
        self.assertEqual(self.inventory(), before)
        self.case.assert_unchanged()


class NativeDomainCanonicalIntent(unittest.TestCase):
    def setUp(self):
        from desktop import native_permissions
        self.bridge = native_permissions
        self.case = repository_fixture.MetadataPermissionRepository()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.repository = StateRepository(self.case.data / 'library.json')
        self.repository.load()
        self.owner = SimpleNamespace(_state_repository=self.repository, _state_maintenance=False)
        self.lib = SimpleNamespace(source=self.case.source_a, source_kind='rekordbox-db',
                                   source_library_id='generated-DBID')
        self.tags = SimpleNamespace(lib=self.lib, verified=True, data_root=self.case.data,
            metadata_permission_epoch=object(), _tag_intent_owner=self.owner)
        self.values = {('settings', 'retained'): 'curation'}

    def capture(self):
        return self.bridge.capture_intent(self.tags, self.lib, ('cues',), self.values)

    def test_historical_grant_cannot_skip_intent_checks(self):
        authority = conversion.ConversionAuthority(database=str(self.lib.source),
            library_id=self.lib.source_library_id, schema_sha256=catalog.SCHEMA_SHA256,
            accepted=True, accepted_reference_sha256='a' * 64)
        self.assertFalse(self.bridge.has_legacy_authority(self.tags, self.lib, 'conversion'))
        legacy = self.case.data / catalog.domain_definition('conversion')[0]
        raw = catalog.encode_authority('conversion', authority)
        legacy.write_bytes(raw)
        legacy.chmod(0o600)
        self.assertEqual(conversion.load_authority(legacy, self.lib.source, self.lib.source_library_id), authority)
        self.assertTrue(self.bridge.has_legacy_authority(self.tags, self.lib, 'conversion'))
        foreign = SimpleNamespace(source=self.case.source_b, source_library_id=self.lib.source_library_id)
        self.assertFalse(self.bridge.has_legacy_authority(self.tags, foreign, 'conversion'))
        self.assertTrue(self.bridge.requires_intent(self.tags, self.lib, 'conversion'))
        with self.assertRaisesRegex(WriteProofError, 'retired'):
            self.bridge.capture_intent(self.tags, self.lib, ('conversion', 'locator'), self.values)
        self.assertEqual(legacy.read_bytes(), raw)
        self.assertFalse(list(self.case.data.rglob('authority.json')))
        self.case.assert_state_unchanged()

    def test_retired_intent_rejected_before_filtering_existing_grants(self):
        for domains in (('conversion',), ('locator',), ('cues', 'conversion', 'locator')):
            with self.subTest(domains=domains), mock.patch.object(repository, 'capture_slot') as capture:
                with self.assertRaisesRegex(WriteProofError, 'retired'):
                    self.bridge.capture_intent(self.tags, self.lib, domains, self.values)
                capture.assert_not_called()

    def test_exact_saved_intent_uses_fresh_proof_at_every_publication_guard(self):
        prepare = self.capture()
        self.values[('settings', 'retained')] = 'caller mutated after capture'
        calls = []
        def publisher(root, source, library_id, domains, *, area, guard):
            self.assertEqual((root, source, library_id, domains, area),
                (self.case.data, self.case.source_a, 'generated-DBID', ('cues',), self.repository.area))
            guard()
            calls.append(True)
            # A different completed writer invalidates even a formerly positive
            # proof whose private selected value still equals the old intent.
            other = StateRepository(self.repository.path)
            other.load()
            other.save({'settings': {'retained': 'newer user edit'}})
            with self.assertRaises(StateChangedError):
                guard()
            raise StateChangedError('generated changed canonical publication')
        with mock.patch.object(self.bridge, 'prepare_native_permissions', side_effect=publisher), \
                self.assertRaises(StateChangedError):
            prepare()
        self.assertEqual(calls, [True])
        self.assertFalse(list(self.case.data.rglob('authority.json')))

    def test_source_repository_restore_epoch_and_maintenance_changes_refuse_before_publisher(self):
        for kind in ('source', 'repository', 'restore', 'epoch', 'maintenance', 'unverified'):
            with self.subTest(kind=kind):
                prepare = self.capture()
                if kind == 'source':
                    self.tags.lib = SimpleNamespace(source=self.case.source_b, source_kind='rekordbox-db',
                                                   source_library_id='generated-DBID')
                elif kind == 'repository':
                    self.owner._state_repository = StateRepository(self.repository.path)
                elif kind == 'restore':
                    self.repository.area.generation += 1
                elif kind == 'epoch':
                    self.tags.metadata_permission_epoch = object()
                elif kind == 'maintenance':
                    self.owner._state_maintenance = True
                else:
                    self.tags.verified = False
                with mock.patch.object(self.bridge, 'prepare_native_permissions') as published, \
                        self.assertRaises(StateChangedError):
                    prepare()
                published.assert_not_called()
                self.tags.lib = self.lib
                self.tags.verified = True
                self.owner._state_repository = self.repository
                self.owner._state_maintenance = False
                if kind == 'restore':
                    self.repository.generation = self.repository.area.generation
        self.case.assert_state_unchanged()

    def test_selected_intent_must_be_durable_and_existing_grants_skip_new_publication(self):
        self.values[('settings', 'retained')] = 'unsaved overlay'
        with mock.patch.object(self.bridge, 'prepare_native_permissions') as published, \
                self.assertRaises(StateChangedError):
            self.capture()()
        published.assert_not_called()
        self.values[('settings', 'retained')] = 'curation'
        authority = CueLibraryAuthority(str(self.case.source_a), 'generated-DBID', catalog.SCHEMA_SHA256, True)
        path = self.case.data / 'rekordbox-cue-authority.json'
        path.write_bytes(catalog.encode_authority('cues', authority))
        original = path.read_bytes()
        with mock.patch.object(self.bridge, 'prepare_native_permissions') as published:
            self.assertEqual(self.capture()(), ())
        published.assert_not_called()
        self.assertEqual(path.read_bytes(), original)
        self.case.assert_state_unchanged()

    def test_scoped_grants_require_fresh_canonical_intent_on_every_subsequent_operation(self):
        self.assertTrue(self.bridge.requires_intent(self.tags, self.lib, 'cues'))
        authority = CueLibraryAuthority(str(self.case.source_a), 'generated-DBID', catalog.SCHEMA_SHA256, True)
        legacy = self.case.data / 'rekordbox-cue-authority.json'
        legacy.write_bytes(catalog.encode_authority('cues', authority))
        legacy_bytes = legacy.read_bytes()
        self.assertFalse(self.bridge.requires_intent(self.tags, self.lib, 'cues'))
        legacy.unlink()
        slot = repository.capture_slot(self.case.data, str(self.case.source_a), 'generated-DBID', 'cues')
        repository.publish_slots((slot,), (authority,), area=self.repository.area, guard=lambda: None)
        legacy.write_bytes(legacy_bytes)
        scoped = repository.capture_slot(self.case.data, str(self.case.source_a), 'generated-DBID', 'cues')
        preserved = scoped.payload.raw, scoped.descriptor.raw, legacy.read_bytes()
        self.assertTrue(self.bridge.requires_intent(self.tags, self.lib, 'cues'))
        with mock.patch.object(self.bridge, 'prepare_native_permissions') as published:
            self.assertEqual(self.capture()(), ())
        published.assert_not_called()
        external = StateRepository(self.repository.path)
        external.load()
        external.save({'settings': {'retained': 'newer canonical cue intent'}})
        self.assertTrue(self.bridge.requires_intent(self.tags, self.lib, 'cues'))
        with mock.patch.object(self.bridge, 'prepare_native_permissions') as published, \
                self.assertRaises(StateChangedError):
            self.capture()()
        published.assert_not_called()
        self.assertEqual((scoped.payload.path.read_bytes(), scoped.descriptor.path.read_bytes(), legacy.read_bytes()),
                         preserved)
        self.assertEqual(repository.authority_from_slot(repository.capture_slot(self.case.data,
            str(self.case.source_a), 'generated-DBID', 'cues')), authority)

    def test_attention_survives_navigation_and_stale_restore_until_new_owner_loaded(self):
        attention = self.bridge.capture_attention(self.owner, 'Reload the saved cue operation')
        self.assertEqual(self.bridge.attention_reason(self.owner, attention), 'Reload the saved cue operation')
        self.tags.lib = SimpleNamespace(source=self.case.source_b, source_kind='rekordbox-db',
                                        source_library_id='another-library')
        self.tags.lib = self.lib
        self.assertEqual(self.bridge.attention_reason(self.owner, attention), 'Reload the saved cue operation')
        self.repository.save({'settings': {'retained': 'newer ordinary canonical checkpoint'}})
        self.assertEqual(self.bridge.attention_reason(self.owner, attention), 'Reload the saved cue operation')
        self.repository.area.generation += 1
        self.assertEqual(self.bridge.attention_reason(self.owner, attention), 'Reload the saved cue operation')
        self.repository.load()
        self.assertEqual(self.repository.generation, self.repository.area.generation)
        self.assertEqual(self.bridge.attention_reason(self.owner, attention), '')
        other_attention = self.bridge.capture_attention(self.owner, 'Old repository needs reload')
        self.owner._state_repository = StateRepository(self.repository.path)
        self.assertEqual(self.bridge.attention_reason(self.owner, other_attention), '')
        self.assertEqual(self.bridge.attention_reason(self.owner, None), '')

    def test_unsafe_permission_namespace_requires_worker_intent_without_gui_admission(self):
        for error in (OSError('generated unreadable slot'), WriteProofError('generated redirected namespace')):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(repository, 'capture_slot', side_effect=error):
                self.assertTrue(self.bridge.requires_intent(self.tags, self.lib, 'cues'))
                with self.assertRaises(type(error)):
                    self.capture()()
        self.assertFalse(list(self.case.data.rglob('authority.json')))


if __name__ == '__main__':
    unittest.main()

"""RB6 family routing through real encrypted consumer fixtures.

Only process/version observations are substituted. Positive cases execute the
ordinary writers and their existing musical/recovery oracles. These technical
compatibility checks do not claim native acceptance of every RB6 patch release.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest import mock

from soundbox import rekordbox_analysis_store as analysis
from soundbox import rekordbox_cbr_analysis_store as cbr
from soundbox import rekordbox_compatibility as compatibility
from soundbox import rekordbox_cue_store as cues
from soundbox import rekordbox_grid_store as grids
from soundbox import rekordbox_installations as installations
from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_metadata_store as text
from soundbox import rekordbox_ordinary_scalar as ordinary
from soundbox import rekordbox_playlist_store as playlists
from soundbox import rekordbox_tags as tags
from soundbox.rekordbox_write import WriteProofError, _connect
from tests import test_analysis_store as wav_fixture
from tests import test_cbr_analysis_store as cbr_fixture
from tests import test_rekordbox_cue_store as cue_fixture
from tests import test_rekordbox_grid_store as grid_fixture
from tests import test_rekordbox_metadata_field_store as field_fixture
from tests import test_rekordbox_metadata_store as text_fixture
from tests import test_rekordbox_tags as tag_fixture
from tests import test_source_playlists as playlist_fixture


VERSIONS = ('6.6.0', '6.8.6', '6.8.8.0308', '6.8.9')


class Interrupted(BaseException):
    pass


class Rekordbox6Compatibility(unittest.TestCase):
    @contextmanager
    def observed(self, version):
        with mock.patch.object(cues, '_installed_version', return_value=version), \
                mock.patch.object(tags, '_installed_version', return_value=version), \
                mock.patch.object(analysis, '_installed_version', return_value=version), \
                mock.patch.object(cbr, '_installed_version', return_value=version):
            yield

    @contextmanager
    def consumer(self, kind, version):
        case = kind()
        case.setUp()
        try:
            with self.observed(version):
                yield case
        finally:
            case.doCleanups()

    def test_family_grammar_accepts_numeric_six_versions_without_broad_prefix_matching(self):
        for version in ('6.0.0', '6.6.0', '6.6.1.0000', '6.8.6', '6.8.7.0303', '6.8.8.0308',
                        '6.8.9', '6.99.999.12345'):
            with self.subTest(version=version):
                self.assertTrue(compatibility.is_rekordbox_6(version))
                self.assertTrue(compatibility.native_versions_compatible(tags.NATIVE_VERSION, version))
                self.assertTrue(compatibility.native_versions_compatible(version, '6.6.0'))
        for version in ('', '6', '6.8', '6.8.8.', '6.8.8.1.2', '6.x', '6.8.8beta',
                        '6.8.8\n', ' 6.8.8', '6.8.8 ', '06.8.8', '60.8.8', '7.0.0',
                        '６.8.8', None, 6, True):
            with self.subTest(version=version):
                self.assertFalse(compatibility.is_rekordbox_6(version))
                self.assertFalse(compatibility.native_versions_compatible(tags.NATIVE_VERSION, version))
                self.assertFalse(compatibility.native_versions_compatible(version, '6.8.8'))
        self.assertFalse(compatibility.native_versions_compatible('7.0.0', '7.0.0'))

    def test_real_domain_authority_constructors_keep_defaults_and_accept_only_rb6(self):
        with tempfile.TemporaryDirectory() as area:
            source = str(Path(area).resolve() / 'master.db')
            schema = 'a' * 64
            constructors = (
                lambda: cues.CueLibraryAuthority(source, 'fixture', schema, True),
                lambda: grids.GridLibraryAuthority(source, 'fixture', schema, True),
                lambda: tags.TagWriteAuthority(source, 'fixture', schema),
                lambda: text.MetadataAuthority(source, 'fixture', schema, True, text.PROFILE),
                lambda: playlists.PlaylistAuthority(source, 'fixture', schema, True),
                lambda: analysis.AnalysisAuthority(source, 'fixture', schema, 'b' * 64, True),
                lambda: cbr.CBRAnalysisAuthority(source, 'fixture', schema, 'c' * 64, True),
                lambda: fields.FieldAuthority(source, 'fixture', schema, 'year', fields.profile_for('year'), True),
            )
            for constructor in constructors:
                original = constructor()
                original_bytes = json.dumps(asdict(original), sort_keys=True).encode()
                for version in VERSIONS:
                    authority = replace(original, application_version=version)
                    self.assertEqual(authority.application_version, version)
                for version in ('7.0.0', '', '6.8', '6.8.8-beta'):
                    with self.subTest(authority=type(original).__name__, version=version), self.assertRaises(WriteProofError):
                        replace(original, application_version=version)
                self.assertEqual(json.dumps(asdict(original), sort_keys=True).encode(), original_bytes)
                self.assertIn(original.application_version, (tags.NATIVE_VERSION, fields.APPLICATION_VERSION))

    def test_side_by_side_six_apps_preserve_observations_and_choose_deterministic_representative(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            expected = []
            for index, version in enumerate(('6.8.9', '6.6.0', '6.8.8.0308', '6.8.9.0000')):
                bundle = root / ('rekordbox fixture ' + str(index)) / 'rekordbox.app'
                info = bundle / 'Contents/Info.plist'
                info.parent.mkdir(parents=True)
                info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': version}))
                expected.append(installations.RekordboxInstallation(bundle, version))
            actual = installations.installed_rekordbox(application_roots=(root,))
            self.assertEqual(set(actual), set(expected))
            for observations in (actual, tuple(reversed(actual))):
                with mock.patch.object(installations, 'installed_rekordbox', return_value=observations):
                    self.assertEqual(installations.installed_version(), '6.8.9.0000')
                self.assertEqual({item.version for item in observations}, {item.version for item in expected})
            for version in ('7.0.0', 'unknown', '6.8'):
                observations = (*actual, installations.RekordboxInstallation(root / 'other.app', version))
                with mock.patch.object(installations, 'installed_rekordbox', return_value=observations):
                    self.assertEqual(installations.installed_version(), '')

    def test_encrypted_cue_add_delete_uses_unchanged_legacy_authority_on_all_six_versions(self):
        for version in VERSIONS:
            with self.subTest(version=version), self.consumer(cue_fixture.PilotCueTransactions, version) as case:
                authority = asdict(case.authority)
                case.test_add_delete_exact_tables_and_native_fields()
                self.assertEqual(asdict(case.authority), authority)

    def test_encrypted_grid_roundtrip_preserves_native_analysis_under_all_six_versions(self):
        for version in VERSIONS:
            with self.subTest(version=version), self.consumer(grid_fixture.GridSourceTransactions, version) as case:
                authority = asdict(case.authority)
                case.test_roundtrip_changes_only_proven_rows_and_sections()
                self.assertEqual(asdict(case.authority), authority)

    def test_encrypted_tag_assignment_keeps_real_rows_and_clock_oracles_across_six_versions(self):
        for version in VERSIONS:
            with self.subTest(version=version), self.consumer(tag_fixture.NativeTagTransactions, version) as case:
                authority = asdict(case.authority)
                case.test_add_matches_native_fields_and_preserves_registry_timestamp()
                self.assertEqual(asdict(case.authority), authority)

    def test_legacy_title_and_artist_writes_keep_original_authority_and_unrelated_tables(self):
        for version in VERSIONS:
            with self.subTest(version=version), self.consumer(text_fixture.NativeMetadataStore, version) as case:
                authority = asdict(case.authority)
                case.test_title_only_updates_measured_columns_and_counter_preserving_xml_other_rows_and_audio()
                before = case.state()
                request = case.writer.capture_request('1', text_fixture.UUID, '/synthetic/song.wav',
                    'artist', 'Fixture new artist', '')
                frozen = deepcopy(request)
                saved = case.writer.apply(request)
                self.assertEqual(saved['Title'], 'After')
                self.assertTrue(saved['ArtistID'])
                after = case.state()
                self.assertEqual({table for table in before['tables'] if before['tables'][table] != after['tables'][table]},
                                 {'djmdContent', 'djmdArtist', 'agentRegistry'})
                self.assertEqual(case.writer.apply(request), saved)
                self.assertEqual(case.state(), after)
                self.assertEqual(request, frozen)
                self.assertEqual(asdict(case.authority), authority)

    def test_playlist_crud_membership_and_xml_lifecycle_use_real_consumer_under_six_versions(self):
        for version in VERSIONS:
            with self.subTest(version=version), self.consumer(playlist_fixture.SourcePlaylists, version) as case:
                authority = asdict(case.authority)
                case.test_native_folder_playlist_song_lifecycle_retains_collection_and_xml_history()
                self.assertEqual(asdict(case.authority), authority)

    def field_case(self, framing):
        if framing == 1:
            case = field_fixture.OrdinaryFieldStore()
            self.addCleanup(case.doCleanups)
            fixture, writer, request = case.fixture('year')
            return fixture.database, fixture.data, writer, request
        if framing == 2:
            case = field_fixture.AnalysedFieldStore()
            self.addCleanup(case.doCleanups)
            fixture, writer, request = case.fixture()
            return fixture.database, fixture.root / 'data', writer, request
        case = text_fixture.NativeMetadataStore()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.mutate("UPDATE djmdContent SET ReleaseYear=2026 WHERE ID='1'")
        authority = fields.FieldAuthority(str(case.database), '123', case.schema,
            'year', ordinary.PROFILE, True, format=fields.AUTHORITY_FORMAT_V3)
        writer = fields.SourceMetadataFieldStore(authority, case.root / 'data')
        request = writer.capture_request('1', text_fixture.UUID, '/synthetic/song.wav',
            'year', 2025, 2026, raw_expected=2026)
        return case.database, case.root / 'data', writer, request

    def test_field_v1_v2_v3_frozen_requests_recover_across_patch_versions_without_restamping(self):
        for framing in (1, 2, 3):
            database, data, writer, request = self.field_case(framing)
            authority_bytes = json.dumps(asdict(writer.authority), sort_keys=True).encode()
            frozen = deepcopy(request)

            def interrupt(phase):
                if phase == 'after-commit':
                    raise Interrupted()

            with self.observed('6.8.8.0308'), mock.patch.object(text, '_fault', side_effect=interrupt):
                with self.assertRaises(Interrupted):
                    writer.apply(request)
            record = json.loads(writer.journal.read_bytes())
            self.assertEqual(record['format'], ('', fields.FORMAT, fields.FORMAT_V2, fields.FORMAT_V3)[framing])
            self.assertEqual(record['request'], frozen)
            self.assertEqual(record['application_version'], writer.authority.application_version)
            with self.observed('6.6.0'):
                cold = fields.SourceMetadataFieldStore(writer.authority, data)
                self.assertEqual(cold.recover(), 'committed')
                saved = cold.apply(request)
            receipt_path = cold._receipt_path(request['operation_id'])
            receipt = receipt_path.read_bytes()
            source_bytes = database.read_bytes()
            with self.observed('6.8.9'):
                replay = fields.SourceMetadataFieldStore(writer.authority, data)
                self.assertEqual(replay.apply(request), saved)
            self.assertEqual(database.read_bytes(), source_bytes)
            self.assertEqual(receipt_path.read_bytes(), receipt)
            self.assertEqual(request, frozen)
            self.assertEqual(json.dumps(asdict(writer.authority), sort_keys=True).encode(), authority_bytes)

    @contextmanager
    def analysis_case(self, kind, version):
        case = kind()
        area = tempfile.TemporaryDirectory()
        case.root = Path(area.name).resolve()
        if kind is cbr_fixture.CBRAnalysisPublication:
            case.raw = (bytes.fromhex('fffb9000') + bytes(413)) * 1226
        try:
            with self.observed(version), mock.patch.object(cues, '_closed'), \
                    mock.patch.object(analysis, 'assert_rekordbox_closed'), \
                    mock.patch.object(cbr, 'assert_rekordbox_closed'):
                case.source, case.authority, case.folder = case.prepare(case.root / 'selected')
                yield case
        finally:
            case.doCleanups()
            area.cleanup()

    def test_wav_analysis_real_prepare_apply_and_replay_keep_authority_and_original_audio(self):
        for version in VERSIONS:
            with self.subTest(version=version), self.analysis_case(wav_fixture.AnalysisPublication, version) as case:
                authority = asdict(case.authority)
                plan = (case.folder / 'plan.json').read_bytes()
                case.test_saved_music_and_packet_commit_together_and_replay_is_idempotent()
                self.assertEqual((case.folder / 'plan.json').read_bytes(), plan)
                self.assertEqual(asdict(case.authority), authority)

    def test_cbr_analysis_real_prepare_apply_and_replay_preserve_native_packet_and_audio_oracles(self):
        for version in VERSIONS:
            with self.subTest(version=version), self.analysis_case(cbr_fixture.CBRAnalysisPublication, version) as case:
                authority = asdict(case.authority)
                plan = (case.folder / 'plan.json').read_bytes()
                case.test_ordinary_cbr_saved_components_commit_idempotently_without_replacing_music()
                self.assertEqual((case.folder / 'plan.json').read_bytes(), plan)
                self.assertEqual(asdict(case.authority), authority)

    def test_unsupported_or_unknown_observed_version_blocks_real_cue_tag_grid_and_metadata_without_writes(self):
        for kind in (cue_fixture.PilotCueTransactions, tag_fixture.NativeTagTransactions,
                     grid_fixture.GridSourceTransactions, text_fixture.NativeMetadataStore,
                     playlist_fixture.SourcePlaylists):
            with self.subTest(consumer=kind.__name__), self.consumer(kind, '6.8.8.0308') as case:
                if kind is cue_fixture.PilotCueTransactions:
                    writer, request, database = case.store, case.request(), case.source
                elif kind is tag_fixture.NativeTagTransactions:
                    writer, request, database = case.store, case.request, case.source
                elif kind is grid_fixture.GridSourceTransactions:
                    writer, request, database = case.store, case.request(), case.source
                elif kind is playlist_fixture.SourcePlaylists:
                    writer, request, database = case.writer, case.request('create', name='Must refuse'), case.database
                else:
                    writer, request, database = case.writer, case.request(), case.database
                before = database.read_bytes()
                xml = database.with_name('masterPlaylists6.xml')
                old_xml = xml.read_bytes() if xml.exists() else None
                for version in ('7.0.0', '', '6.8.8-beta'):
                    with self.subTest(version=version), self.observed(version), self.assertRaises(WriteProofError):
                        writer.apply(request)
                    self.assertEqual(database.read_bytes(), before)
                    self.assertEqual(xml.read_bytes() if xml.exists() else None, old_xml)
                    self.assertFalse(writer.journal.exists())

    def test_schema_drift_remains_a_real_writer_refusal_under_a_compatible_six_version(self):
        for kind in (cue_fixture.PilotCueTransactions, tag_fixture.NativeTagTransactions,
                     grid_fixture.GridSourceTransactions, text_fixture.NativeMetadataStore,
                     playlist_fixture.SourcePlaylists):
            with self.subTest(consumer=kind.__name__), self.consumer(kind, '6.8.9') as case:
                if kind is cue_fixture.PilotCueTransactions:
                    writer, request, database = case.store, case.request(), case.source
                elif kind is tag_fixture.NativeTagTransactions:
                    writer, request, database = case.store, case.request, case.source
                elif kind is grid_fixture.GridSourceTransactions:
                    writer, request, database = case.store, case.request(), case.source
                elif kind is playlist_fixture.SourcePlaylists:
                    writer, request, database = case.writer, case.request('create', name='Must refuse'), case.database
                else:
                    writer, request, database = case.writer, case.request(), case.database
                connection = _connect(database)
                try:
                    connection.execute('CREATE TABLE unknown_schema_change(ID TEXT)')
                finally:
                    connection.close()
                before = database.read_bytes()
                with self.assertRaises(WriteProofError):
                    writer.apply(request)
                self.assertEqual(database.read_bytes(), before)
                self.assertFalse(writer.journal.exists())

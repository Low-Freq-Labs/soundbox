"""Exact generated permission revocation; no source access or issuer exists here."""
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

from soundbox import metadata_permission_lifecycle as lifecycle
from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_hot_cue_profile as analysed
from soundbox.rekordbox_write import WriteProofError


class ExactPermissionRevocation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / 'AppData'
        self.data.mkdir(mode=0o755)
        self.authority = fields.FieldAuthority(str(self.root / 'Source' / 'master.db'),
            'generated-library', 'a' * 64, 'year', fields.profile_for('year'), True)
        self.path = self.data / fields.authority_filename('year')
        self.raw = (json.dumps(asdict(self.authority), indent=2) + '\n').encode()
        self.path.write_bytes(self.raw)

    def capture(self):
        return lifecycle.capture_permission(self.data, self.authority)

    def no_stages(self):
        self.assertEqual(list(self.data.glob('.*.revoke-*')), [])

    def test_all_twenty_five_explicit_field_profile_pairs_keep_historical_formats_and_disable_exact_grant(self):
        historical = {
            'title': 'unicode-active-artist-retirement-v4',
            'artist': 'unicode-active-artist-retirement-v4',
            'album': 'ascii-local-bare-album-create-replace-v1',
            'genre': 'ascii-local-bare-genre-replace-v1',
            'label': 'ascii-local-bare-label-create-replace-v1',
            'year': 'local-bare-year-v1',
            'release_date': 'local-bare-complete-release-date-v1',
            'comments': 'ascii-local-bare-comments-v1',
            'play_count': 'local-bare-dj-play-count-0-2-v1',
            'rating': 'local-bare-star-rating-v1',
            'color': 'local-bare-color-catalog-v1',
            'hot_cue_auto_load': 'local-bare-hot-cue-auto-load-v1',
            'key': 'local-bare-existing-key-catalog-v1',
            'lyricist': 'ascii-local-bare-lyricist-v1',
        }
        expected = {(field, profile): 'soundbox-native-metadata-field-authority-v1'
                    for field, profile in historical.items()}
        expected['hot_cue_auto_load', analysed.PROFILE] = 'soundbox-native-metadata-field-authority-v2'
        expected.update({(field, 'rekordbox-6.8.8.0308-ordinary-local-scalar-v1'):
                         'soundbox-native-metadata-field-authority-v3'
                         for field in ('year', 'comments', 'rating', 'color', 'key')})
        expected.update({(field, 'rekordbox-6-ordinary-local-related-v1'):
                         'soundbox-native-metadata-field-authority-v4'
                         for field in ('album', 'genre', 'label')})
        expected.update({(field, 'unicode-album-cloud-metadata-v5'):
                         'soundbox-native-metadata-field-authority-v5'
                         for field in ('title', 'artist')})
        self.assertEqual(len(fields.PROFILE_PAIRS), 25)
        self.assertEqual(set(fields.PROFILE_PAIRS), set(expected))
        for index, ((field, profile), authority_format) in enumerate(expected.items()):
            with self.subTest(field=field, profile=profile):
                self.assertEqual(fields.profile_formats(profile)[2], authority_format)
                authority = fields.FieldAuthority(str(self.root / ('Source' + str(index)) / 'master.db'),
                    'generated-' + str(index), 'a' * 64, field, profile, True,
                    format=authority_format)
                path = self.data / fields.authority_filename(field, profile=profile)
                original = (json.dumps(asdict(authority), indent=2) + '\n').encode()
                path.write_bytes(original)
                wrong_format = ('soundbox-native-metadata-field-authority-v1'
                                if authority_format.endswith('-v5') else
                                'soundbox-native-metadata-field-authority-v5')
                for unsupported in (wrong_format, 'soundbox-native-metadata-field-authority-v6'):
                    with self.assertRaises(WriteProofError):
                        replace(authority, format=unsupported)
                    self.assertEqual(path.read_bytes(), original)
                untouched = {p.name: p.read_bytes() for p in self.data.iterdir() if p != path}
                capture = lifecycle.capture_permission(self.data, authority)
                guarded = mock.Mock()
                with mock.patch('soundbox.rekordbox_write._connect',
                                side_effect=AssertionError('Permission publication accessed source SQL')):
                    result = lifecycle.revoke_permission(capture, guard=guarded)
                disabled = replace(authority, accepted=False)
                self.assertEqual(result.authority, disabled)
                self.assertEqual(json.loads(path.read_bytes()), {**asdict(authority), 'accepted': False})
                self.assertEqual(result.previous_sha256, hashlib.sha256(original).hexdigest())
                self.assertEqual(result.disabled_sha256, hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertGreaterEqual(guarded.call_count, 2)
                self.assertIsNone(fields.load_authority(path, Path(authority.database), authority.library_id,
                                                       field, profile=profile))
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual({p.name: p.read_bytes() for p in self.data.iterdir() if p != path}, untouched)
                with self.assertRaises(WriteProofError):
                    lifecycle.capture_permission(self.data, authority)
                self.no_stages()

    def test_capture_preserves_absent_disabled_foreign_malformed_duplicate_and_wrong_typed_occupants(self):
        self.path.unlink()
        with self.assertRaises((OSError, WriteProofError)):
            self.capture()
        self.assertFalse(self.path.exists())
        body = asdict(self.authority)
        values = (b'{', b'[]', b'{}', b' ' * 65537,
            json.dumps({**body, 'accepted': False}).encode(),
            json.dumps({**body, 'accepted': 1}).encode(),
            json.dumps({**body, 'database': str(self.root / 'Foreign' / 'master.db')}).encode(),
            json.dumps({**body, 'library_id': 'foreign'}).encode(),
            json.dumps({**body, 'profile': 'unmeasured'}).encode(),
            json.dumps({**body, 'extra': True}).encode(),
            self.raw.rstrip()[:-1] + b',"accepted":true}')
        for raw in values:
            with self.subTest(raw=raw[:90]):
                self.path.write_bytes(raw)
                with self.assertRaises((OSError, ValueError, TypeError, WriteProofError)):
                    self.capture()
                self.assertEqual(self.path.read_bytes(), raw)
                self.no_stages()

    def test_observed_same_bytes_replacement_and_new_foreign_slot_refuse_without_replacement(self):
        capture = self.capture()
        retained = self.data / 'retained-original.json'
        self.path.rename(retained)
        self.path.write_bytes(self.raw)
        with self.assertRaises(WriteProofError):
            lifecycle.revoke_permission(capture, guard=lambda: None)
        self.assertEqual((self.path.read_bytes(), retained.read_bytes()), (self.raw, self.raw))
        capture = self.capture()
        foreign = json.dumps({**asdict(self.authority), 'library_id': 'foreign'}).encode()
        self.path.write_bytes(foreign)
        with self.assertRaises(WriteProofError):
            lifecycle.revoke_permission(capture, guard=lambda: None)
        self.assertEqual(self.path.read_bytes(), foreign)
        self.no_stages()

    def test_parent_replacement_refuses_and_preserves_both_exact_slot_entities(self):
        capture = self.capture()
        retained = self.root / 'retained-AppData'
        self.data.rename(retained)
        self.data.mkdir()
        self.path.write_bytes(self.raw)
        with self.assertRaises(WriteProofError):
            lifecycle.revoke_permission(capture, guard=lambda: None)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual((retained / self.path.name).read_bytes(), self.raw)
        self.no_stages()

    def test_symlink_hardlink_and_directory_slot_captures_refuse_without_adoption(self):
        retained = self.data / 'retained-original.json'
        self.path.rename(retained)
        self.path.symlink_to(retained)
        with self.assertRaises((OSError, WriteProofError)):
            self.capture()
        self.assertTrue(self.path.is_symlink())
        self.path.unlink()
        os.link(retained, self.path)
        with self.assertRaises(WriteProofError):
            self.capture()
        self.assertEqual((self.path.read_bytes(), retained.read_bytes()), (self.raw, self.raw))
        self.path.unlink()
        self.path.mkdir()
        with self.assertRaises((OSError, WriteProofError)):
            self.capture()
        self.assertTrue(self.path.is_dir())
        self.assertEqual(retained.read_bytes(), self.raw)

    def test_changed_slot_at_final_guard_preserves_foreign_bytes_and_retires_only_owned_stage(self):
        capture = self.capture()
        foreign = json.dumps({**asdict(self.authority), 'library_id': 'foreign'}).encode()
        calls = []

        def guard():
            calls.append(True)
            if len(calls) == 2:
                self.path.write_bytes(foreign)

        with self.assertRaises(WriteProofError):
            lifecycle.revoke_permission(capture, guard=guard)
        self.assertEqual(self.path.read_bytes(), foreign)
        self.assertEqual(len(calls), 2)
        self.no_stages()

    def test_guard_or_stage_fsync_failure_preserves_original_accepted_grant(self):
        capture = self.capture()
        for boundary in ('first-guard', 'last-guard', 'stage-fsync'):
            with self.subTest(boundary=boundary):
                calls = []

                def guard():
                    calls.append(True)
                    if boundary == 'first-guard' or boundary == 'last-guard' and len(calls) == 2:
                        raise WriteProofError('Generated lifecycle ownership changed')

                with mock.patch.object(lifecycle.os, 'fsync',
                    side_effect=OSError('Generated stage fsync failure')) if boundary == 'stage-fsync' else \
                        mock.patch.object(lifecycle, '_MAX_PERMISSION_BYTES', 65536):
                    with self.assertRaises((OSError, WriteProofError)):
                        lifecycle.revoke_permission(capture, guard=guard)
                self.assertEqual(self.path.read_bytes(), self.raw)
                self.no_stages()

    def test_directory_fsync_failure_after_publication_never_restores_the_accepted_grant(self):
        capture = self.capture()
        original = lifecycle.os.fsync

        def fsync(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                raise OSError('Generated permission-directory durability failure')
            return original(descriptor)

        with mock.patch.object(lifecycle.os, 'fsync', fsync), self.assertRaises(OSError):
            lifecycle.revoke_permission(capture, guard=lambda: None)
        self.assertIs(json.loads(self.path.read_bytes())['accepted'], False)
        with self.assertRaises(WriteProofError):
            self.capture()
        self.no_stages()

    def test_failed_independent_disabled_readback_never_restores_the_accepted_grant(self):
        capture = self.capture()
        original = lifecycle._read_slot
        calls = []

        def read(root, authority):
            calls.append(authority.accepted)
            if authority.accepted is False:
                raise OSError('Generated post-publication readback failure')
            return original(root, authority)

        with mock.patch.object(lifecycle, '_read_slot', read), self.assertRaises(OSError):
            lifecycle.revoke_permission(capture, guard=lambda: None)
        self.assertIs(json.loads(self.path.read_bytes())['accepted'], False)
        self.assertEqual(calls, [True, True, False])
        self.no_stages()

    def test_appdata_mutex_serializes_cooperating_mutations_across_different_source_grants(self):
        capture = self.capture()
        other = replace(self.authority, database=str(self.root / 'Other' / 'master.db'),
                        field='rating', profile=fields.profile_for('rating'))
        other_path = self.data / fields.authority_filename('rating')
        other_raw = json.dumps(asdict(other)).encode()
        other_path.write_bytes(other_raw)
        other_capture = lifecycle.capture_permission(self.data, other)
        observed = []

        def guard():
            with self.assertRaisesRegex(WriteProofError, 'Another metadata permission operation'):
                lifecycle.revoke_permission(other_capture, guard=lambda: None)
            observed.append(other_path.read_bytes())

        lifecycle.revoke_permission(capture, guard=guard)
        self.assertEqual(observed, [other_raw, other_raw])
        lifecycle.revoke_permission(other_capture, guard=lambda: None)
        self.assertIs(json.loads(other_path.read_bytes())['accepted'], False)
        self.assertIs(json.loads(self.path.read_bytes())['accepted'], False)
        self.no_stages()

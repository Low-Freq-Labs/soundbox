"""Build provenance stamping and verification."""

from __future__ import annotations

import plistlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import app_provenance


class AppProvenance(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sb-provenance-")
        self.root = Path(self.temp.name)
        self.app = self.root / "Soundbox.app"
        self.info = self.app / "Contents" / "Info.plist"
        self.info.parent.mkdir(parents=True)
        self.info.write_bytes(plistlib.dumps({"CFBundleName": "Soundbox"}))
        self.metadata = {
            "version": "1.2.3",
            "revision": "abc123",
            "build": "456",
            "dirty": False,
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_stamp_records_version_revision_build_and_source_state(self):
        with mock.patch.object(
                app_provenance, "source_metadata",
                return_value=self.metadata):
            app_provenance.stamp(self.app, self.root)
        with self.info.open("rb") as handle:
            info = plistlib.load(handle)
        self.assertEqual(info["CFBundleShortVersionString"], "1.2.3")
        self.assertEqual(info["CFBundleVersion"], "456")
        self.assertEqual(info["SoundboxSourceRevision"], "abc123")
        self.assertFalse(info["SoundboxSourceDirty"])

    def test_verify_rejects_dirty_or_wrong_revision(self):
        with mock.patch.object(
                app_provenance, "source_metadata",
                return_value=self.metadata), mock.patch.object(
                    app_provenance.subprocess, "run",
                    return_value=subprocess.CompletedProcess([], 0)):
            app_provenance.stamp(self.app, self.root)
            self.assertTrue(app_provenance.verify(self.app, self.root)[0])
            with self.info.open("rb") as handle:
                info = plistlib.load(handle)
            for key, value in (
                ("SoundboxSourceDirty", True),
                ("SoundboxSourceRevision", "other"),
                ("CFBundleShortVersionString", "0.0.0"),
                ("CFBundleVersion", "999"),
            ):
                with self.subTest(key=key):
                    self.info.write_bytes(plistlib.dumps({**info, key: value}))
                    self.assertFalse(app_provenance.verify(self.app, self.root)[0])

    def test_dirty_checkout_and_invalid_signature_cannot_verify(self):
        with mock.patch.object(
                app_provenance, "source_metadata", return_value=self.metadata):
            app_provenance.stamp(self.app, self.root)
        with mock.patch.object(
                app_provenance.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0)), mock.patch.object(
                    app_provenance, "source_metadata",
                    return_value={**self.metadata, "dirty": True}):
            ok, message = app_provenance.verify(self.app, self.root)
            self.assertFalse(ok)
            self.assertIn("checkout is dirty", message)
        with mock.patch.object(
                app_provenance.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 1)):
            ok, message = app_provenance.verify(self.app, self.root)
            self.assertFalse(ok)
            self.assertIn("signature", message)

    def personal_manifest(self, *, profile='personal'):
        path = self.app / 'Contents' / 'Resources' / 'soundbox-build.json'
        path.parent.mkdir()
        path.write_text(json.dumps(dict(profile=profile, modules=[dict(id='desktop'), dict(id='engine')],
                                        source_sha256='ab' * 32)))
        return path

    def test_fresh_personal191_keeps_actual_git_revision_dirty_state_and_manifest_identity(self):
        manifest = self.personal_manifest()
        before_manifest = manifest.read_bytes()
        actual_git = dict(self.metadata, build='190', revision='a1' * 20, dirty=True)
        with mock.patch.object(app_provenance, 'source_metadata', return_value=actual_git):
            result = app_provenance.stamp(self.app, self.root, build_number='191')
        stamped = plistlib.loads(self.info.read_bytes())
        self.assertEqual(result, {**actual_git, 'build': '191'})
        self.assertEqual(stamped['CFBundleVersion'], '191')
        self.assertEqual(stamped['SoundboxGitBuild'], '190')
        self.assertTrue(stamped['SoundboxLocalBuild'])
        self.assertEqual(stamped['SoundboxSourceRevision'], actual_git['revision'])
        self.assertTrue(stamped['SoundboxSourceDirty'])
        self.assertEqual(stamped['SoundboxSourceFingerprint'], 'ab' * 32)
        self.assertEqual(stamped['SoundboxBuildProfile'], 'personal')
        self.assertEqual(stamped['SoundboxModules'], ['desktop', 'engine'])
        self.assertEqual(manifest.read_bytes(), before_manifest)
        self.assertEqual(actual_git['build'], '190')

    def test_invalid_local_numbers_leave_fresh_plist_and_manifest_byte_exact(self):
        manifest = self.personal_manifest()
        before_info, before_manifest = self.info.read_bytes(), manifest.read_bytes()
        metadata = dict(self.metadata, build='190')
        for value in ('0', '0191', '190', '189', '-191', '+191', '１９１', '191.0', '191\n', 191, True):
            with self.subTest(value=value), \
                    mock.patch.object(app_provenance, 'source_metadata', return_value=metadata), \
                    self.assertRaises(ValueError):
                app_provenance.stamp(self.app, self.root, build_number=value)
            self.assertEqual(self.info.read_bytes(), before_info)
            self.assertEqual(manifest.read_bytes(), before_manifest)

    def test_public_or_missing_manifest_cannot_receive_personal_build_override(self):
        manifest = self.personal_manifest(profile='public')
        before_info, before_manifest = self.info.read_bytes(), manifest.read_bytes()
        with mock.patch.object(app_provenance, 'source_metadata', return_value=dict(self.metadata, build='190')):
            with self.assertRaisesRegex(ValueError, 'personal'):
                app_provenance.stamp(self.app, self.root, build_number='191')
            self.assertEqual(self.info.read_bytes(), before_info)
            self.assertEqual(manifest.read_bytes(), before_manifest)
            manifest.unlink()
            with self.assertRaisesRegex(ValueError, 'personal'):
                app_provenance.stamp(self.app, self.root, build_number='191')
            self.assertEqual(self.info.read_bytes(), before_info)

    def test_personal_local_build_never_claims_matching_committed_git_history(self):
        self.personal_manifest()
        with mock.patch.object(app_provenance, 'source_metadata', return_value=dict(self.metadata, build='190')), \
                mock.patch.object(app_provenance.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)):
            app_provenance.stamp(self.app, self.root, build_number='191')
            ok, reason = app_provenance.verify(self.app, self.root)
        self.assertFalse(ok)
        self.assertIn('build number', reason)


if __name__ == "__main__":
    unittest.main()

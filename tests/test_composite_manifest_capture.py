"""One captured manifest binds its model/digest despite a later replacement."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from soundbox import engine, manifest, dual_ipod
from soundbox.device_manifest_capture import read_device_manifest
from soundbox.dual_ipod import _read_existing_manifest, composite_device_drift
from soundbox.library import Library


class CompositeManifestCapture(unittest.TestCase):
    def setUp(self):
        area=tempfile.TemporaryDirectory();self.addCleanup(area.cleanup)
        self.root=Path(area.name);self.path=manifest.manifest_path(self.root)
        self.path.parent.mkdir()
        self.first=dict(schema=3,profile=manifest.COMPOSITE_EXPORT_PROFILE,playlists={},files={},generation=1)
        self.second={**self.first,'generation':2}
        self.before=json.dumps(self.first).encode();self.after=json.dumps(self.second).encode()
        self.path.write_bytes(self.before)

    def test_drift_parses_each_fresh_observation_once_and_preserves_strict_errors(self):
        for row in (self.first, self.second, dict(schema=2, playlists={}, files={})):
            raw = json.dumps(row).encode()
            self.path.write_bytes(raw)
            with patch.object(json, 'loads', wraps=json.loads) as loads:
                model, observed = engine.capture_device_drift_manifest(self.root)
            self.assertEqual(loads.call_count, 1)
            self.assertEqual(observed, raw)
            self.assertEqual(model, row if row['schema'] == 3 else manifest.parse(raw))
        for encoding in ('utf-8-sig', 'utf-16', 'utf-32'):
            self.path.write_bytes(json.dumps(self.first).encode(encoding))
            with self.assertRaisesRegex(ValueError, 'unreadable'):
                engine.capture_device_drift_manifest(self.root)

    def replace_after_capture(self):
        reads=[]
        def read(root):
            raw=read_device_manifest(root)
            reads.append(root)
            self.path.write_bytes(self.after)
            return raw
        return read,reads

    def test_planning_model_payload_and_digest_are_from_one_fresh_read(self):
        read,reads=self.replace_after_capture()
        with patch.object(dual_ipod,'read_device_manifest',read):
            data,raw,digest=_read_existing_manifest(self.root)
        self.assertEqual(len(reads),1)
        self.assertEqual(data,self.first)
        self.assertEqual(raw,self.before)
        self.assertEqual(digest,hashlib.sha256(self.before).hexdigest())
        self.assertEqual(self.path.read_bytes(),self.after)
        # The next operation performs its own new read.
        self.assertEqual(_read_existing_manifest(self.root)[0],self.second)

    def test_poll_recovery_binding_hashes_the_same_observed_payload(self):
        read,reads=self.replace_after_capture()
        with patch.object(manifest,'read_device_manifest',read), \
                patch('soundbox.dual_ipod._matching_interrupted_recovery',return_value=None) as recovery:
            self.assertIsNone(composite_device_drift(Library({},[],'synthetic'),self.root))
        self.assertEqual(len(reads),1)
        self.assertEqual(recovery.call_args.args[1],self.first)
        self.assertEqual(recovery.call_args.args[2],hashlib.sha256(self.before).hexdigest())
        self.assertEqual(self.path.read_bytes(),self.after)

    def test_strict_parser_keeps_legacy_profile_pioneer_exclusion_and_error_behavior(self):
        for profile in [manifest.COMPOSITE_EXPORT_PROFILE,*manifest.LEGACY_COMPOSITE_EXPORT_PROFILES]:
            value={**self.first,'profile':profile,'files':{'/PIONEER/rekordbox/export.pdb':{'owned':True},
                                                        '/Music/fixture.wav':{'owned':True}}}
            raw=json.dumps(value).encode()
            parsed=manifest.parse_composite(raw)
            self.assertEqual(parsed['files'],{'/Music/fixture.wav':{'owned':True}})
            parsed['files'].clear()
            self.assertTrue(manifest.parse_composite(raw)['files'])
        for raw in (b'[]',b'{}',b'invalid',b'\xff',b'\xef\xbb\xbf'+self.before):
            with self.subTest(raw=raw[:10]):
                with self.assertRaises(ValueError):manifest.parse_composite(raw)

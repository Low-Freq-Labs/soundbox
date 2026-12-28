"""Generated standalone writer journeys for additions, ownership and stops."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import struct
import tempfile
from threading import Event, Thread
import unittest
from unittest import mock
import wave

from soundbox import manifest, sync
from soundbox.library import Library, Playlist, Track
from soundbox.operation_control import (CancellationEvent, CancellationReason,
    operation_scope, request_cancel)
from soundbox.rockbox_export_stream import RockboxExportStream
from soundbox.rockbox_media import RockboxMediaCache


class _ManifestValidator:
    """Permission boundary supplied by a captured host, checked against real IO."""
    def __init__(self, target, payload):
        self.target, self.payload = target, payload

    def __call__(self):
        if manifest.read_device_manifest(self.target) != self.payload:
            raise RuntimeError('Captured manifest precondition changed')

    def bind_manifest(self, payload):
        return _ManifestValidator(self.target, payload)


class RockboxStreamWriterTests(unittest.TestCase):
    def test_preflight_identity_failure_returns_interruption(self):
        import errno
        session = sync.DeviceSession(self.target, [], create=False)
        error = sync.DestinationWriteError(errno.EIO, 'lost mount')
        with mock.patch.object(session, 'revalidate', side_effect=error):
            result = sync.run(self.library, [self.first], self.target, dry_run=False, _session=session)
        self.assertTrue(result.device_write_interrupted)
        self.assertFalse(result.publication_complete)
        self.assertIn('lost mount', result.playlists[0].errors[0])
        self.assertEqual(list(self.target.iterdir()), [])

    def test_inventory_and_artwork_revalidation_failures_stop(self):
        import errno
        original = sync.DeviceSession.revalidate
        for stage in ('plan', 'artwork', 'resync'):
            armed = []
            def revalidate(session):
                if armed:
                    raise sync.DestinationWriteError(errno.EIO, 'lost after ' + stage)
                original(session)
            owner, name = ((sync.rockbox_config, 'theme_album_art_sides')
                           if stage == 'artwork' else (sync, 'plan'))
            operation = getattr(owner, name)
            def arm(*args, **kwargs):
                result = operation(*args, **kwargs)
                armed.append(True)
                return result
            with self.subTest(stage=stage), mock.patch.object(owner, name, arm), mock.patch.object(
                    sync.DeviceSession, 'revalidate', revalidate):
                if stage == 'resync':
                    result = sync.resync(self.library, self.target)
                else:
                    result = self.run_writer(RockboxExportStream())
                self.assertTrue(result.device_write_interrupted)
                self.assertIn('lost after ' + stage, result.playlists[0].errors[0])
                self.assertFalse(result.publication_complete)
                self.assertEqual(list(self.target.iterdir()), [])

    def test_copy_failure_survives_cache_discard_failure(self):
        import errno
        error = sync.DestinationWriteError(errno.EIO, 'copy offline')
        with (
            mock.patch.object(sync.DeviceSession, 'atomic_copy', side_effect=error) as copy,
            mock.patch.object(self.cache, 'discard', side_effect=sync.RockboxMediaError('discard failed')),
            mock.patch.object(sync.DeviceSession, 'atomic_write') as write,
        ):
            result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertTrue(result.device_write_interrupted)
        self.assertFalse(result.publication_complete)
        self.assertIn('copy offline', result.playlists[0].errors[0])
        self.assertTrue(any('discard failed' in e for e in result.playlists[0].errors))
        copy.assert_called_once()
        write.assert_not_called()

    def test_manifest_refusal_preserves_other_install(self):
        first = self.target / 'Playlists/First.m3u8'
        second = self.target / 'Playlists/Second.m3u8'
        self._replace_during_manifest_flush(first)
        installed = second.stat().st_ino, second.read_bytes()
        first.rename(self.root / 'disputed')
        retry = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertTrue(retry.publication_complete, retry.playlists)
        self.assertEqual((second.stat().st_ino, second.read_bytes()), installed)

    def test_manifest_refusal_does_not_authorize_swapped_name(self):
        first = self.target / 'Playlists/First.m3u8'
        second = self.target / 'Playlists/Second.m3u8'
        self._replace_during_manifest_flush(first)
        installed = second.stat().st_ino, second.read_bytes()
        foreign = first.stat().st_ino
        retry = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertFalse(retry.publication_complete)
        self.assertEqual(first.stat().st_ino, foreign)
        self.assertTrue(any('unowned playlist' in e for e in retry.playlists[0].errors))
        self.assertTrue(manifest.load(self.target)['files']['/Playlists/Second.m3u8']['owned'])
        self.assertEqual((second.stat().st_ino, second.read_bytes()), installed)

    def test_playlist_arrival_during_flush_survives_and_blocks_success(self):
        import os
        destination = self.target / 'Playlists' / 'First.m3u8'
        flush = os.fsync
        arrivals = []
        def during_flush(fd):
            flush(fd)
            if list(destination.parent.glob('*.sbpart')) and not arrivals:
                with destination.open('xb') as arrival:
                    arrival.write(b'foreign')
                arrivals.append(destination)
        with mock.patch.object(os, 'fsync', during_flush):
            report = self.run_writer(RockboxExportStream())
        self.assertEqual(arrivals, [destination])
        self.assertEqual(destination.read_bytes(), b'foreign')
        self.assertFalse(report.publication_complete)
        self.assertTrue(report.playlists[0].errors)
        current = manifest.load(self.target)
        self.assertNotIn('/Playlists/First.m3u8', current['files'])
        self.assertEqual(current['playlists']['first']['sig'], 'partial')

    def test_unowned_alternate_playlist_is_preserved_and_conflict_remains_pending(self):
        import hashlib
        suffix = hashlib.sha1(self.second.pid.encode()).hexdigest()[:6]
        foreign = self.target / 'Playlists' / f'First_{suffix}.m3u8'
        foreign.parent.mkdir()
        foreign.write_bytes(b'unowned')
        selected = [self.first, replace(self.second, name='First?')]
        report = self.run_writer(RockboxExportStream(), selected=selected)
        self.assertFalse(report.publication_complete)
        self.assertFalse(report.device_write_interrupted)
        self.assertTrue(report.playlists[1].errors)
        self.assertEqual(foreign.read_bytes(), b'unowned')
        self.assertEqual(manifest.load(self.target)['playlists']['second']['sig'], 'partial')

    def test_sanitized_name_alternate_cannot_replace_another_playlist(self):
        import hashlib
        suffix = hashlib.sha1(self.second.pid.encode()).hexdigest()[:6]
        named = Playlist(f'First_{suffix}', [], ['2'], pid='third')
        selected = [self.first, named, replace(self.second, name='First?')]
        expected = {'First': 1, named.name: 1, f'First_{suffix}-2': 3}
        for order in (selected, list(reversed(selected))):
            result = self.run_writer(RockboxExportStream(), selected=order)
            self.assertTrue(result.publication_complete)
            self.assertEqual({item.stem for item in self.target.rglob('*.m3u8')}, set(expected))
            for name, count in expected.items():
                self.assert_playlist(name, count)
            self.assertIn('Song 2.wav', self.assert_playlist(named.name, 1)[0])

    def _interrupt_after_first_playlist(self, volume_uuid=""):
        import errno
        original = sync.DeviceSession.atomic_write
        def write(session, path, data, **kwargs):
            if path.name == 'Second.m3u8':
                raise OSError(errno.EIO, 'offline')
            return original(session, path, data, **kwargs)
        with mock.patch.object(sync.DeviceSession, 'atomic_write', write):
            report = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid=volume_uuid)
        self.assertTrue(report.device_write_interrupted)
        self.assertIsNone(manifest.read_device_manifest(self.target))
        first = self.target / 'Playlists/First.m3u8'
        self.assertTrue(first.is_file())
        return first

    def test_late_retirement_conflict_keeps_exact_sibling_retry_evidence(self):
        self._late_retirement_retry(cached=True)

    def test_late_retirement_retry_without_local_proof_preserves_uncertain_sibling(self):
        self._late_retirement_retry(cached=False)

    def _late_retirement_retry(self, *, cached):
        import hashlib

        def export(selected):
            if cached:
                return self.run_writer(RockboxExportStream(), selected=selected)
            return sync.run(self.library, selected, self.target, layout='flat', dry_run=False)

        self.assertTrue(export([self.first, self.second]).publication_complete)
        baseline = manifest.read_device_manifest(self.target)
        first = self.target / 'Playlists/First.m3u8'
        second = self.target / 'Playlists/Second.m3u8'
        original = first.read_bytes()
        other_identity = second.stat().st_ino
        token = hashlib.sha256(b'Playlists/Second.m3u8').hexdigest()
        claim = self.target / '.soundbox' / f'playlist-retire-{token}.m3u8'
        write = sync.DeviceSession.atomic_write

        def arrive(session, path, data, **kwargs):
            result = write(session, path, data, **kwargs)
            if path.name == first.name:
                claim.write_bytes(b'disputed')
            return result

        changed = [replace(self.first, keys=['0', '0']), self.second]
        with mock.patch.object(sync.DeviceSession, 'atomic_write', arrive):
            report = export(changed)
        self.assertFalse(report.publication_complete)
        self.assertFalse(report.device_write_interrupted)
        self.assertTrue(any(claim.name in error for item in report.playlists for error in item.errors))
        self.assertEqual(claim.read_bytes(), b'disputed')
        installed_bytes = first.read_bytes()
        self.assertNotEqual(installed_bytes, original)
        installed = first.stat().st_ino
        self.assertEqual(second.stat().st_ino, other_identity)
        self.assertEqual(manifest.read_device_manifest(self.target), baseline)

        claim.rename(self.root / 'retained')
        retry = export(changed)
        if cached:
            self.assertTrue(retry.publication_complete, retry.playlists)
        else:
            self.assertFalse(retry.publication_complete)
            self.assertTrue(any('unowned playlist conflict' in error for error in retry.playlists[0].errors))
        self.assertEqual(first.stat().st_ino, installed)
        self.assertEqual(first.read_bytes(), installed_bytes)
        self.assert_playlist('First', 2)

    def _move_interrupted_volume(self, volume_uuid):
        first = self._interrupt_after_first_playlist(volume_uuid=volume_uuid)
        relative = first.relative_to(self.target)
        self.target = self.target.rename(self.root / 'USB 1')
        return self.target / relative

    def test_drifted_resync_adopts_verified_installed_sibling(self):
        import errno
        initial = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid='A')
        self.assertTrue(initial.publication_complete)
        self.library.playlists = [replace(self.first, keys=['0', '0']), replace(self.second, keys=['1'])]

        def resync():
            return sync.resync(self.library, self.target, rockbox_media_cache=self.cache, volume_uuid='A')

        first = self.target / 'Playlists/First.m3u8'
        original = first.read_bytes()
        baseline = manifest.read_device_manifest(self.target)
        write = sync.DeviceSession.atomic_write

        def stop(session, path, data, **kwargs):
            if path.name == 'Second.m3u8':
                raise OSError(errno.EIO, 'offline')
            return write(session, path, data, **kwargs)

        with mock.patch.object(sync.DeviceSession, 'atomic_write', stop):
            self.assertTrue(resync().device_write_interrupted)
        self.assertEqual(manifest.read_device_manifest(self.target), baseline)
        installed = first.read_bytes(), first.stat().st_ino
        self.assertNotEqual(installed[0], original)
        result = resync()
        self.assertTrue(result.publication_complete, result.playlists)
        self.assertEqual((first.read_bytes(), first.stat().st_ino), installed)
        self.assert_playlist('First', 2)
        self.assert_playlist('Second', 1)

    def test_retry_reads_legacy_uuid_receipt_at_original_path(self):
        from soundbox import transaction_outcome
        record = transaction_outcome.record_outcome

        def previous_writer(*args, **kwargs):
            kwargs.pop('playlist_volume_uuid', None)
            record(*args, **kwargs)

        with mock.patch.object(transaction_outcome, 'record_outcome', previous_writer):
            first = self._interrupt_after_first_playlist(volume_uuid='A')
        original = first.read_bytes(), first.stat().st_ino
        result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid='A')
        self.assertTrue(result.publication_complete, result.playlists)
        self.assertEqual((first.read_bytes(), first.stat().st_ino), original)

    def test_volume_uuid_finds_installed_sibling_after_mount_path_change(self):
        first = self._move_interrupted_volume('A')
        original = first.read_bytes(), first.stat().st_ino
        write = sync.DeviceSession.atomic_write

        def guard(session, path, data, **kwargs):
            self.assertNotEqual(path.name, first.name, 'Verified sibling must not be rewritten')
            return write(session, path, data, **kwargs)

        with mock.patch.object(sync.DeviceSession, 'atomic_write', guard):
            result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid='A')
        self.assertTrue(result.publication_complete, result.playlists)
        self.assertEqual((first.read_bytes(), first.stat().st_ino), original)
        self.assertTrue(manifest.load(self.target)['files']['/Playlists/First.m3u8']['owned'])
        self.assert_playlist('Second', 3)

    def _assert_moved_sibling_refused(self, first, volume_uuid):
        original = first.read_bytes(), first.stat().st_ino
        result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid=volume_uuid)
        self.assertFalse(result.publication_complete)
        self.assertTrue(result.playlists[0].errors)
        self.assertEqual((first.read_bytes(), first.stat().st_ino), original)
        self.assertNotIn('/Playlists/First.m3u8', manifest.load(self.target)['files'])

    def test_moved_sibling_without_uuid_cannot_use_mount_identity_alone(self):
        self._assert_moved_sibling_refused(self._move_interrupted_volume(''), '')

    def test_moved_sibling_requires_same_uuid(self):
        self._assert_moved_sibling_refused(self._move_interrupted_volume('A'), 'B')

    def test_moved_sibling_requires_exact_manifest_predecessor(self):
        first = self._move_interrupted_volume('A')
        manifest.save(self.target, manifest._empty())
        self._assert_moved_sibling_refused(first, 'A')

    def test_moved_sibling_requires_original_entity_even_for_identical_bytes(self):
        first = self._move_interrupted_volume('A')
        replacement = first.with_suffix('.other')
        replacement.write_bytes(first.read_bytes())
        replacement.replace(first)
        self._assert_moved_sibling_refused(first, 'A')

    def test_moved_sibling_requires_fresh_bytes_with_restored_timestamp(self):
        import os
        first = self._move_interrupted_volume('A')
        info = first.stat()
        with first.open('r+b') as writer:
            writer.write(b'x' * info.st_size)
        os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual(manifest.playlist_entity(info), manifest.playlist_entity(first.stat()))
        self._assert_moved_sibling_refused(first, 'A')

    def test_retry_refuses_changed_predecessor_even_with_matching_playlist(self):
        first = self._interrupt_after_first_playlist(volume_uuid='A')
        original = first.stat()
        manifest.save(self.target, manifest._empty())
        result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid='A')
        self.assertFalse(result.publication_complete)
        self.assertEqual(first.stat().st_ino, original.st_ino)
        self.assertNotIn('/Playlists/First.m3u8', manifest.load(self.target)['files'])

    def test_retry_refuses_changed_playlist_even_with_equal_size_and_time(self):
        import os
        first = self._interrupt_after_first_playlist(volume_uuid='A')
        original = first.stat()
        changed = b'X' * original.st_size
        first.write_bytes(changed)
        os.utime(first, ns=(original.st_atime_ns, original.st_mtime_ns))
        result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid='A')
        self.assertFalse(result.publication_complete)
        self.assertEqual(first.read_bytes(), changed)
        self.assertNotIn('/Playlists/First.m3u8', manifest.load(self.target)['files'])

    def test_retry_refuses_matching_file_on_another_volume_at_same_path(self):
        first = self._interrupt_after_first_playlist(volume_uuid='A')
        original = first.stat()
        result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second], volume_uuid='B')
        self.assertFalse(result.publication_complete)
        self.assertEqual(first.stat().st_ino, original.st_ino)
        self.assertNotIn('/Playlists/First.m3u8', manifest.load(self.target)['files'])

    def _replace_during_manifest_flush(self, first):
        import os
        flush = os.fsync
        swapped = []
        def replace_when_staged(fd):
            flush(fd)
            if not swapped and list((self.target / '.soundbox').glob('*.sbpart')):
                copy = first.with_suffix('.foreign')
                copy.write_bytes(first.read_bytes())
                copy.replace(first)
                swapped.append(first.stat().st_ino)
        with mock.patch.object(os, 'fsync', replace_when_staged):
            report = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertEqual(swapped, [first.stat().st_ino])
        self.assertFalse(report.publication_complete)
        self.assertIsNone(manifest.read_device_manifest(self.target))

    def test_recovered_playlist_swap_during_manifest_flush_blocks_ownership(self):
        self._replace_during_manifest_flush(self._interrupt_after_first_playlist())

    def test_new_playlist_swap_during_manifest_flush_blocks_ownership(self):
        self._replace_during_manifest_flush(self.target / 'Playlists/First.m3u8')

    def test_terminal_readback_refuses_identical_foreign_playlist(self):
        first = self._interrupt_after_first_playlist()
        record = manifest.record_export
        def publish(*args, **kwargs):
            result = record(*args, **kwargs)
            copy = first.with_suffix('.foreign')
            copy.write_bytes(first.read_bytes())
            copy.replace(first)
            return result
        with mock.patch.object(manifest, 'record_export', publish):
            report = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertFalse(report.publication_complete)
        self.assertTrue(any('replaced' in error for row in report.playlists for error in row.errors))

        current = manifest.load(self.target)
        self.assertFalse(current['files']['/Playlists/First.m3u8']['owned'])
        self.assertEqual(current['playlists']['first']['sig'], 'partial')
        identity = first.stat().st_ino
        retry = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertFalse(retry.publication_complete)
        self.assertEqual(first.stat().st_ino, identity)
        self.assertTrue(any('ownership' in error for row in retry.playlists for error in row.errors))

        first.unlink()
        recovered = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertTrue(recovered.publication_complete)
        self.assertTrue(manifest.load(self.target)['files']['/Playlists/First.m3u8']['owned'])

    def test_terminal_symlink_substitution_withdraws_ownership(self):
        first = self.target / 'Playlists/First.m3u8'
        outside = self.root / 'foreign'
        outside.write_bytes(b'protected')
        record = manifest.record_export

        def substitute(*args, **kwargs):
            result = record(*args, **kwargs)
            first.unlink()
            first.symlink_to(outside)
            return result

        with mock.patch.object(manifest, 'record_export', substitute):
            result = self.run_writer(RockboxExportStream())
        self.assertFalse(result.publication_complete)
        self.assertTrue(first.is_symlink())
        self.assertEqual(outside.read_bytes(), b'protected')
        current = manifest.load(self.target)
        self.assertFalse(current['files']['/Playlists/First.m3u8']['owned'])
        self.assertEqual(current['playlists']['first']['sig'], 'partial')

    def test_later_export_cannot_replace_identical_foreign_playlist(self):
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        foreign = first.with_suffix('.foreign')
        foreign.write_bytes(first.read_bytes())
        identity = foreign.stat().st_ino
        foreign.replace(first)
        retry = self.run_writer(RockboxExportStream())
        self.assertFalse(retry.publication_complete)
        self.assertEqual(first.stat().st_ino, identity)

    def test_owned_playlist_substitution_after_stage_check_preserves_foreign_file(self):
        from soundbox import device_staging
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        foreign = first.with_suffix('.foreign')
        foreign.write_bytes(b'foreign')
        identity = foreign.stat().st_ino
        require = device_staging._require_stage

        def late(*args):
            require(*args)
            if args[0] == first.resolve() and foreign.exists():
                foreign.replace(first)

        with mock.patch.object(device_staging, '_require_stage', late):
            result = self.run_writer(RockboxExportStream())
        self.assertFalse(foreign.exists())
        self.assertFalse(result.publication_complete)
        self.assertEqual(first.stat().st_ino, identity)
        self.assertEqual(first.read_bytes(), b'foreign')

    def test_owned_playlist_late_arrival_after_claim_preserves_both_files(self):
        from soundbox import device_staging
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        original = first.read_bytes()
        rename = device_staging._rename_new
        claims = []

        def arrive(parent, source, destination):
            rename(parent, source, destination)
            if source == first.name:
                claims.append(first.parent / destination)
                with first.open('xb') as entry:
                    entry.write(b'foreign')

        with mock.patch.object(device_staging, '_rename_new', arrive):
            result = self.run_writer(RockboxExportStream())
        self.assertFalse(result.publication_complete)
        self.assertEqual(first.read_bytes(), b'foreign')
        claim, = claims
        self.assertEqual(claim.read_bytes(), original)
        self.assertIn(claim.name, str(result.playlists[0].errors))

    def test_open_writer_edit_during_playlist_claim_prevents_install(self):
        self._assert_open_writer_edit(after_install=False)

    def test_open_writer_edit_after_playlist_install_prevents_disposal(self):
        self._assert_open_writer_edit(after_install=True)

    def _assert_open_writer_edit(self, *, after_install):
        import os
        from soundbox import device_staging
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        claim = first.with_name(device_staging.previous_claim(first.name))
        info = first.stat()
        changed = b'x' * info.st_size
        rename = device_staging._rename_new
        edits = []

        def edit(parent, source, destination):
            rename(parent, source, destination)
            if destination == (first.name if after_install else claim.name):
                edits.append(destination)
                writer.write(changed)
                os.utime(writer.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
                self.assertEqual(claim.stat().st_ino, info.st_ino)

        with first.open('r+b', buffering=0) as writer, mock.patch.object(device_staging, '_rename_new', edit):
            result = self.run_writer(RockboxExportStream(), selected=[replace(self.first, keys=['0', '0'])])
        self.assertEqual(len(edits), 1)
        self.assertFalse(result.publication_complete)
        self.assertTrue(result.playlists[0].errors)
        self.assertEqual(first.exists(), after_install)
        self.assertEqual(claim.read_bytes(), changed)

    def test_owned_playlist_requires_bytes_even_when_identity_matches(self):
        import os
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        before = first.stat()
        foreign = b'x' * before.st_size
        # Truncating first can free the cluster that supplies the FAT inode.
        with first.open('r+b') as stream:
            stream.write(foreign)
        os.utime(first, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(manifest.playlist_entity(first.stat()), manifest.playlist_entity(before))
        self.assertFalse(self.run_writer(RockboxExportStream()).publication_complete)
        self.assertEqual(first.read_bytes(), foreign)

    def test_legacy_owned_playlist_requires_saved_bytes_before_upgrade(self):
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        original = first.read_bytes()
        key = '/Playlists/First.m3u8'
        previous = manifest.load(self.target)
        del previous['files'][key]['published_entity']
        manifest.save(self.target, previous)
        foreign = b'x' * len(original)
        first.write_bytes(foreign)
        self.assertFalse(self.run_writer(RockboxExportStream()).publication_complete)
        self.assertEqual(first.read_bytes(), foreign)
        first.write_bytes(original)
        retry = self.run_writer(RockboxExportStream())
        self.assertTrue(retry.publication_complete, retry.playlists)
        self.assertEqual(manifest.load(self.target)['files'][key]['published_entity'],
                         manifest.playlist_entity(first.stat()))

    def test_lost_owned_install_ack_retains_both_generations_without_adoption(self):
        import errno
        from soundbox import device_staging
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        original = first.read_bytes()
        baseline = manifest.read_device_manifest(self.target)
        rename = device_staging._rename_new
        claims = []

        def lose_ack(parent, source, destination):
            rename(parent, source, destination)
            if source == first.name:
                claims.append(first.parent / destination)
            if destination == first.name:
                raise OSError(errno.EIO, 'lost install acknowledgement')

        selected = [replace(self.first, keys=['0', '0'])]
        with mock.patch.object(device_staging, '_rename_new', lose_ack):
            result = self.run_writer(RockboxExportStream(), selected=selected)
        self.assertTrue(result.device_write_interrupted)
        self.assertEqual(baseline, manifest.read_device_manifest(self.target))
        claim, = claims
        installed = first.read_bytes()
        self.assertNotEqual(installed, original)
        retry = self.run_writer(RockboxExportStream(), selected=selected)
        self.assertFalse(retry.publication_complete)
        self.assertIn(claim.name, str(retry.playlists[0].errors))
        self.assertEqual(first.read_bytes(), installed)
        self.assertEqual(claim.read_bytes(), original)

    def test_failed_install_does_not_restore_a_substituted_claim(self):
        import errno
        from soundbox import device_staging
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        original = first.read_bytes()
        retained = first.with_suffix('.retained')
        claims = []
        rename = device_staging._rename_new

        def substitute(parent, source, destination):
            if destination == first.name and not retained.exists():
                claim, = claims
                claim.rename(retained)
                claim.write_bytes(b'foreign')
                raise OSError(errno.ENOSPC, 'install failed')
            rename(parent, source, destination)
            if source == first.name:
                claims.append(first.parent / destination)

        with mock.patch.object(device_staging, '_rename_new', substitute):
            result = self.run_writer(RockboxExportStream())
        self.assertFalse(result.publication_complete)
        self.assertEqual(retained.read_bytes(), original)
        self.assertFalse(first.exists())
        claim, = claims
        self.assertEqual(claim.read_bytes(), b'foreign')
        self.assertFalse(self.run_writer(RockboxExportStream()).publication_complete)
        self.assertFalse(first.exists())
        self.assertEqual(claim.read_bytes(), b'foreign')

    def test_interrupted_owned_playlist_claim_resumes_without_directory_scan(self):
        import errno
        from soundbox import device_staging
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        original = first.read_bytes()
        baseline = manifest.read_device_manifest(self.target)
        rename = device_staging._rename_new
        claims = []

        def lose_ack(parent, source, destination):
            rename(parent, source, destination)
            if source == first.name:
                claims.append(first.parent / destination)
                raise OSError(errno.EIO, 'lost claim acknowledgement')

        with mock.patch.object(device_staging, '_rename_new', lose_ack):
            result = self.run_writer(RockboxExportStream())
        self.assertTrue(result.device_write_interrupted)
        self.assertEqual(baseline, manifest.read_device_manifest(self.target))
        claim, = claims
        self.assertEqual(claim.read_bytes(), original)
        self.assertFalse(first.exists())
        retry = self.run_writer(RockboxExportStream())
        self.assertTrue(retry.publication_complete, retry.playlists)
        self.assertEqual(first.read_bytes(), original)
        self.assertFalse(claim.exists())

    def test_playlist_stat_eio_after_manifest_flush_does_not_clean_stage(self):
        import errno
        import os
        from soundbox import device_staging
        first = self.target.resolve() / 'Playlists/First.m3u8'
        stages = self.target / '.soundbox'
        flush, lstat = os.fsync, Path.lstat
        ready = False
        failed = False
        later = []
        def arm(fd):
            nonlocal ready
            flush(fd)
            ready = bool(list(stages.glob('*.sbpart')))
        def observe(path):
            nonlocal failed
            if ready and path == first:
                failed = True
                raise OSError(errno.EIO, 'playlist unavailable')
            return lstat(path)
        def track(operation):
            def call(*args, **kwargs):
                if failed and (operation.__name__ == '_owned' or 'dir_fd' in kwargs
                               or 'dst_dir_fd' in kwargs):
                    later.append(operation.__name__)
                return operation(*args, **kwargs)
            return call
        with mock.patch.object(os, 'fsync', arm), mock.patch.object(Path, 'lstat', observe), \
                mock.patch.object(device_staging, '_owned', track(device_staging._owned)), \
                mock.patch.object(os, 'unlink', track(os.unlink)), mock.patch.object(os, 'replace', track(os.replace)):
            report = self.run_writer(RockboxExportStream())
        self.assertTrue(failed)
        self.assertTrue(report.device_write_interrupted)
        self.assertFalse(report.publication_complete)
        self.assertEqual(later, [])
        retained, = stages.glob('.soundbox-*.sbpart')
        self.assertIn('first', manifest.parse(retained.read_bytes())['playlists'])
        # macOS may create an AppleDouble companion on a FAT volume.
        for other in set(stages.glob('*.sbpart')) - {retained}:
            self.assertEqual(other.name, '._' + retained.name)
            self.assertEqual(other.read_bytes()[:8], bytes.fromhex('0005160700020000'))
        self.assertIsNone(manifest.read_device_manifest(self.target))
        self.assertTrue(list((self.cache.root / 'transaction-outcomes-v1').glob('*.json')))

    def test_uncertain_playlist_publication_does_not_grant_custody(self):
        import errno
        from soundbox import device_staging
        rename = device_staging._rename_new
        def fail_after_rename(parent, temporary, name):
            rename(parent, temporary, name)
            if name == 'First.m3u8':
                raise OSError(errno.EIO, 'lost rename acknowledgement')
        with mock.patch.object(device_staging, '_rename_new', fail_after_rename):
            report = self.run_writer(RockboxExportStream())
        self.assertTrue(report.device_write_interrupted)
        first = self.target / 'Playlists/First.m3u8'
        original = first.stat()
        retry = self.run_writer(RockboxExportStream())
        self.assertFalse(retry.publication_complete)
        self.assertEqual(first.stat().st_ino, original.st_ino)
        self.assertNotIn('/Playlists/First.m3u8', manifest.load(self.target)['files'])

    def test_retry_recovers_the_earlier_exclusive_playlist_publication(self):
        first = self._interrupt_after_first_playlist()
        original = first.stat()
        result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertTrue(result.publication_complete, result.playlists)
        self.assertEqual(first.stat().st_ino, original.st_ino)
        row = manifest.load(self.target)['files']['/Playlists/First.m3u8']
        self.assertTrue(row['owned'])
        self.assertEqual(row['source'], 'first')

    def test_retry_refuses_identical_playlist_replacement(self):
        first = self._interrupt_after_first_playlist()
        replacement = first.with_suffix('.other')
        replacement.write_bytes(first.read_bytes())
        replacement.replace(first)
        original = first.stat()
        result = self.run_writer(RockboxExportStream(), selected=[self.first, self.second])
        self.assertFalse(result.publication_complete)
        self.assertEqual(first.stat().st_ino, original.st_ino)
        self.assertNotIn('/Playlists/First.m3u8', manifest.load(self.target)['files'])

    def test_playlist_and_manifest_destination_failures_stop_publication(self):
        import errno
        selected = [self.first, self.second]
        self.run_writer(RockboxExportStream(), selected=selected)
        original = sync.DeviceSession.atomic_write
        for failed in (1, 2, 3):
            with self.subTest(failed=failed):
                baseline = manifest.read_device_manifest(self.target)
                attempts = []
                def write(session, path, data, **kwargs):
                    attempts.append(path)
                    if len(attempts) >= failed:
                        raise OSError(errno.EIO, 'offline')
                    return original(session, path, data, **kwargs)
                with mock.patch.object(sync.DeviceSession, 'atomic_write', write):
                    report = self.run_writer(RockboxExportStream(), selected=selected)
                self.assertEqual(len(attempts), failed)
                self.assertTrue(report.device_write_interrupted)
                self.assertFalse(report.publication_complete)
                self.assertEqual(baseline, manifest.read_device_manifest(self.target))
                self.assertTrue(self.run_writer(RockboxExportStream(), selected=selected).publication_complete)
        with mock.patch.object(sync, '_verify_playlist_readback', side_effect=OSError(errno.EIO, 'offline')):
            report = self.run_writer(RockboxExportStream(), selected=selected)
        self.assertTrue(report.device_write_interrupted)
        self.assertFalse(report.publication_complete)
        self.assertTrue(self.run_writer(RockboxExportStream(), selected=selected).publication_complete)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sources = self.root / 'sources'
        self.sources.mkdir()
        self.target = self.root / 'USB'
        self.target.mkdir()
        self.tracks = {}
        for index in range(3):
            path = self.sources / f'{index}.wav'
            with wave.open(str(path), 'wb') as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(44100)
                output.writeframes(struct.pack('<h', index + 1) * 2 * 441)
            identity = str(index)
            self.tracks[identity] = Track(identity, f'Song {index}', 'Fixture', path.as_uri())
        self.library = Library(self.tracks, [], self.sources / 'source.xml')
        self.first = Playlist('First', [], ['0'], pid='first')
        self.second = Playlist('Second', [], ['0', '1', '1'], pid='second')
        self.cache = RockboxMediaCache(self.root / 'cache')
        self.addCleanup(self.cache.clear)

    def run_writer(self, stream, *, event=None, selected=None, library=None, progress=None,
                   artwork=None, inputs=None, volume_uuid=""):
        with operation_scope(event):
            return sync.run(library or self.library, selected or [self.first], self.target,
                layout='flat', concise_playlists=True, dry_run=False,
                rockbox_media_cache=self.cache, _extension_stream=stream, volume_uuid=volume_uuid,
                should_cancel=event.is_set if event is not None else None,
                on_progress=progress, validate_artwork=artwork, validate_inputs=inputs)

    def assert_playlist(self, name, count):
        payload = (self.target / 'Playlists' / f'{name}.m3u8').read_text()
        lines = [line for line in payload.splitlines() if line and not line.startswith('#')]
        self.assertEqual(len(lines), count)
        for line in lines:
            self.assertTrue((self.target / line.lstrip('/')).is_file())
        return lines

    def test_real_copy_accepts_overlap_without_old_acquisition_and_uses_delta_exclusions(self):
        notifications = []
        stream = RockboxExportStream(notifications.append)
        self.addCleanup(stream.close)
        ticket = stream.accept()
        held, release = Event(), Event()
        result = []
        copied = sync.DeviceSession.atomic_copy
        def copy(session, source, destination, **kwargs):
            if not held.is_set():
                held.set()
                self.assertTrue(release.wait(5))
            return copied(session, source, destination, **kwargs)
        observed = []
        prepare = self.cache.prepare
        def prepared(source, **kwargs):
            observed.append(Path(source).name)
            return prepare(source, **kwargs)
        source_before = {track.path: track.path.read_bytes() for track in self.tracks.values()}
        delta_library = Library(dict(self.tracks), [], self.library.source)
        delta_library.hidden_ids = frozenset({'2'})
        delta_library.removed_by_playlist = {'second': {'1'}}
        # The filtered per-delta intention is different from the initial one.
        selected = replace(self.second, keys=['0', '1', '2'])
        with mock.patch.object(sync.DeviceSession, 'atomic_copy', copy), \
                mock.patch.object(self.cache, 'prepare', side_effect=prepared):
            worker = Thread(target=lambda: result.append(self.run_writer(stream)))
            worker.start()
            self.assertTrue(held.wait(5))
            delta = stream.prepare(ticket, delta_library, [selected], self.target, media_cache=self.cache)
            self.assertEqual(delta.playlist_entries['second']['tracks'], ['0'])
            release.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertTrue(result[0].publication_complete)
        self.assertEqual(observed, ['0.wav'])
        self.assert_playlist('First', 1)
        self.assert_playlist('Second', 1)
        recorded = manifest.load(self.target)
        self.assertEqual(recorded['playlists']['second']['tracks'], ['0'])
        self.assertEqual(stream.published_tickets, {ticket})
        self.assertEqual([row['kind'] for row in notifications], ['initial', 'delta'])
        self.assertEqual(notifications[1]['ticket'], ticket)
        self.assertEqual(source_before, {path: path.read_bytes() for path in source_before})
        self.assertTrue(stream.finish_if_idle())

    def test_late_final_catalog_addition_resumes_without_replanning_old_media(self):
        stream = RockboxExportStream()
        self.addCleanup(stream.close)
        held, release = Event(), Event()
        first_result = []
        write = sync.DeviceSession.atomic_write
        def writing(session, path, payload, **kwargs):
            if Path(path).suffix == '.m3u8' and not held.is_set():
                held.set()
                self.assertTrue(release.wait(5))
            return write(session, path, payload, **kwargs)
        observed = []
        prepare = self.cache.prepare
        def prepared(source, **kwargs):
            observed.append(Path(source).name)
            return prepare(source, **kwargs)
        with mock.patch.object(sync.DeviceSession, 'atomic_write', writing), \
                mock.patch.object(self.cache, 'prepare', side_effect=prepared):
            capture = _ManifestValidator(self.target, None)
            worker = Thread(target=lambda: first_result.append(self.run_writer(stream, inputs=capture)))
            worker.start()
            self.assertTrue(held.wait(5))
            ticket = stream.accept()
            stream.prepare(ticket, self.library, [self.second], self.target, media_cache=self.cache,
                           validate_inputs=capture)
            self.assertFalse(stream.finish_if_idle())
            release.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertTrue(first_result[0].publication_complete)
            self.assertNotIn(ticket, stream.published_tickets)
            old = self.target / 'Playlists/First.m3u8'
            old_epoch = old.stat().st_ino, old.stat().st_mtime_ns
            with mock.patch.object(sync, 'plan', side_effect=AssertionError('old source replan')):
                second_result = self.run_writer(stream)
            self.assertTrue(second_result.publication_complete)
            self.assertEqual((old.stat().st_ino, old.stat().st_mtime_ns), old_epoch)
        self.assertEqual(observed, ['0.wav', '1.wav'])
        self.assert_playlist('First', 1)
        self.assert_playlist('Second', 3)
        self.assertEqual(stream.published_tickets, {ticket})
        self.assertTrue(stream.finish_if_idle())

    def test_addition_failure_releases_ticket_and_does_not_abort_base(self):
        stream = RockboxExportStream()
        self.addCleanup(stream.close)
        ticket = stream.accept()
        held, release = Event(), Event()
        reports = []
        def progress(done, total, label):
            if done == total and label and not held.is_set():
                held.set()
                self.assertTrue(release.wait(5))
        worker = Thread(target=lambda: reports.append(self.run_writer(stream, progress=progress)))
        worker.start()
        self.assertTrue(held.wait(5))
        with self.assertRaisesRegex(ValueError, 'unique'):
            stream.prepare(ticket, self.library, [replace(self.second, name='First')],
                           self.target, media_cache=self.cache)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertTrue(reports[0].publication_complete)
        self.assertEqual(len(stream.errors), 1)
        self.assertFalse(stream.has_work)
        self.assert_playlist('First', 1)
        self.assertFalse((self.target / 'Playlists/Second.m3u8').exists())

    def test_typed_nonuser_stop_keeps_prior_playlists_and_manifest_byte_exact(self):
        self.run_writer(RockboxExportStream())
        old = {path: path.read_bytes() for path in [self.target / 'Playlists/First.m3u8',
                                                  self.target / '.soundbox/manifest.json']}
        for reason in (CancellationReason.STALE, CancellationReason.DISCONNECTED,
                       CancellationReason.SHUTDOWN, CancellationReason.FAILURE):
            with self.subTest(reason=reason):
                event = CancellationEvent()
                stream = RockboxExportStream()
                def progress(done, total, label):
                    if done == 1:
                        request_cancel(event, reason)
                report = self.run_writer(stream, event=event,
                    selected=[replace(self.first, keys=['1', '2'])], progress=progress)
                stream.close()
                self.assertTrue(report.cancelled)
                self.assertFalse(report.publication_complete)
                self.assertEqual({path: path.read_bytes() for path in old}, old)
                self.assertTrue(report.completed_media)

    def test_user_cancel_zero_usable_preserves_prior_and_usable_partial_replaces(self):
        self.run_writer(RockboxExportStream())
        old = {path: path.read_bytes() for path in [self.target / 'Playlists/First.m3u8',
                                                  self.target / '.soundbox/manifest.json']}
        event = CancellationEvent()
        def before_first(done, total, label):
            if done == 0 and not label:
                request_cancel(event, CancellationReason.USER_CANCEL)
        report = self.run_writer(RockboxExportStream(), event=event,
            selected=[replace(self.first, keys=['1', '2'])], progress=before_first)
        self.assertTrue(report.cancelled)
        self.assertEqual({path: path.read_bytes() for path in old}, old)
        event = CancellationEvent()
        def progress(done, total, label):
            if done == 1:
                request_cancel(event, CancellationReason.USER_CANCEL)
        report = self.run_writer(RockboxExportStream(), event=event,
            selected=[replace(self.first, keys=['1', '2'])], progress=progress)
        self.assertTrue(report.cancelled)
        self.assertFalse(report.publication_complete)
        self.assertEqual(len(report.completed_media), 1)
        self.assert_playlist('First', 1)
        self.assertEqual(manifest.load(self.target)['playlists']['first']['sig'], 'partial')

    def test_new_delta_source_inside_target_refuses_before_admission(self):
        stream = RockboxExportStream()
        self.addCleanup(stream.close)
        self.run_writer(stream)
        ticket = stream.accept()
        inside = self.target / 'foreign.wav'
        inside.write_bytes(self.tracks['1'].path.read_bytes())
        tracks = {**self.tracks, 'inside': replace(self.tracks['1'], track_id='inside', location_uri=inside.as_uri())}
        library = Library(tracks, [], self.library.source)
        with self.assertRaisesRegex(RuntimeError, 'overlaps'):
            stream.prepare(ticket, library, [replace(self.second, keys=['inside'])],
                           self.target, media_cache=self.cache)
        self.assertFalse(stream.has_work)
        self.assertEqual(inside.read_bytes(), self.tracks['1'].path.read_bytes())

    def test_new_logical_alias_reuses_admitted_source_without_stat_or_preparation(self):
        stream = RockboxExportStream()
        self.addCleanup(stream.close)
        self.run_writer(stream)
        ticket = stream.accept()
        source = self.tracks['0'].path
        alias = replace(self.tracks['0'], track_id='alias')
        library = Library({**self.tracks, 'alias': alias}, [], self.library.source)
        selected = replace(self.second, keys=['alias', '0', 'alias'])
        original_stat = Path.stat
        def stat(path, *args, **kwargs):
            if path == source:
                raise AssertionError('An admitted audio source was observed again')
            return original_stat(path, *args, **kwargs)
        with mock.patch.object(Path, 'stat', stat), \
                mock.patch.object(self.cache, 'prepare', side_effect=AssertionError('An admitted audio source was prepared again')):
            delta = stream.prepare(ticket, library, [selected], self.target, media_cache=self.cache)
            self.assertFalse(delta.prepared)
            report = self.run_writer(stream)
        self.assertTrue(report.publication_complete)
        lines = self.assert_playlist('Second', 3)
        self.assertEqual(len(set(lines)), 1)

    def test_delta_artwork_validation_uses_its_own_capture(self):
        stream = RockboxExportStream()
        self.addCleanup(stream.close)
        ticket = stream.accept()
        held, release = Event(), Event()
        seen = []
        def initial_artwork(identity):
            self.assertEqual(identity, '0')
            seen.append(('initial', identity))
        def added_artwork(identity):
            self.assertEqual(identity, '1')
            seen.append(('delta', identity))
        def progress(done, total, label):
            if done == 1 and not held.is_set():
                held.set()
                self.assertTrue(release.wait(5))
        reports = []
        worker = Thread(target=lambda: reports.append(self.run_writer(stream,
            progress=progress, artwork=initial_artwork)))
        worker.start()
        self.assertTrue(held.wait(5))
        stream.prepare(ticket, self.library, [replace(self.second, keys=['1'])], self.target,
            media_cache=self.cache, validate_artwork=added_artwork)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertTrue(reports[0].publication_complete)
        self.assertEqual(seen, [('initial', '0'), ('delta', '1')])

    def test_new_song_cannot_replace_a_late_arrival(self):
        self.run_writer(RockboxExportStream())
        playlist = self.target / 'Playlists/First.m3u8'
        before = playlist.read_bytes()
        copy = sync.copy_stream
        destinations = []
        original = sync.DeviceSession.atomic_copy
        def copy_track(session, source, destination, **kwargs):
            destinations.append(destination)
            return original(session, source, destination, **kwargs)
        def stream(*args, **kwargs):
            copy(*args, **kwargs)
            with destinations[0].open('xb') as handle:
                handle.write(b'foreign')
        with mock.patch.object(sync.DeviceSession, 'atomic_copy', copy_track), \
                mock.patch.object(sync, 'copy_stream', stream):
            report = self.run_writer(RockboxExportStream(), selected=[replace(self.first, keys=['1'])])
        self.assertFalse(report.publication_complete)
        arrival, = destinations
        self.assertEqual(arrival.read_bytes(), b'foreign')
        self.assertEqual(playlist.read_bytes(), before)
        self.assertFalse(report.completed_media)
        self.assertFalse(list(arrival.parent.glob('*.sbpart')))
        self.assertNotIn('/' + arrival.relative_to(self.target.resolve()).as_posix(), manifest.load(self.target)['files'])

    def test_repair_stat_failure_never_reports_previous_digest(self):
        self._copy_stat_failure(missing=False, stale_digest=True)

    def test_repair_stat_failure_with_incomplete_prior_row(self):
        self._copy_stat_failure(missing=False, stale_digest=False)

    def test_missing_target_stat_failure_never_reports_previous_digest(self):
        self._copy_stat_failure(missing=True, stale_digest=True)

    def test_missing_target_stat_failure_with_incomplete_prior_row(self):
        self._copy_stat_failure(missing=True, stale_digest=False)

    def _copy_stat_failure(self, *, missing, stale_digest):
        import errno
        import hashlib
        import json
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        first = self.target / 'Playlists/First.m3u8'
        saved = manifest.load(self.target)
        key, = (path for path, row in saved['files'].items() if row['kind'] == 'track')
        failed = self.target.resolve() / key.lstrip('/')
        old = failed.read_bytes()
        if missing:
            failed.unlink()
        if not stale_digest:
            saved['files'][key].pop('sha256')
            manifest.save(self.target, saved)
        baseline = first.read_bytes(), manifest.read_device_manifest(self.target)
        (self.sources / '0.wav').write_bytes((self.sources / '2.wav').read_bytes())
        selected = [replace(self.first, keys=['1', '0', '2'])]
        copy = sync.DeviceSession.atomic_copy
        stat = Path.stat
        writes = []
        faults = []

        def install(session, source, destination, **kwargs):
            self.assertFalse(faults, 'copy after destination failure')
            result = copy(session, source, destination, **kwargs)
            writes.append(destination)
            return result

        def observe(path, *args, **kwargs):
            if path == failed and failed in writes:
                faults.append(path)
                raise OSError(errno.EIO, 'post-install metadata unavailable')
            return stat(path, *args, **kwargs)

        with mock.patch.object(sync.DeviceSession, 'atomic_copy', install), \
                mock.patch.object(Path, 'stat', observe), \
                mock.patch.object(sync.DeviceSession, 'atomic_write', side_effect=AssertionError('catalog write')):
            report = self.run_writer(RockboxExportStream(), selected=selected)
        self.assertEqual(faults, [failed])
        self.assertEqual([path.name for path in writes], ['Song 1.wav', 'Song 0.wav'])
        self.assertNotEqual(failed.read_bytes(), old)
        self.assertEqual((first.read_bytes(), manifest.read_device_manifest(self.target)), baseline)
        self.assertTrue(report.device_write_interrupted)
        self.assertFalse(report.publication_complete)
        self.assertTrue(any('post-install metadata unavailable' in error for error in report.playlists[0].errors))
        self.assertEqual(report.playlists[0].copied, 1)
        good = writes[0]
        completed, = report.completed_media
        expected = ['/' + good.relative_to(self.target.resolve()).as_posix(), good.stat().st_size,
                    hashlib.sha256(good.read_bytes()).hexdigest()]
        self.assertEqual(list(completed[:3]), expected)
        self.assertEqual(report.bytes_to_copy, expected[1])
        receipt, = (self.cache.root / 'transaction-outcomes-v1').glob('*.json')
        self.assertEqual(json.loads(receipt.read_bytes())['verified_before_failure'], [expected])

    def test_cached_owned_repair_preview_is_read_only(self):
        self.assertTrue(self.run_writer(RockboxExportStream()).publication_complete)
        media, = self.target.rglob('Song 0.wav')
        media.write_bytes(b'changed')
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in self.target.rglob('*') if p.is_file()}
        with mock.patch.object(sync.DeviceSession, 'atomic_copy', side_effect=AssertionError('preview write')):
            result = sync.run(self.library, [self.first], self.target, dry_run=True, rockbox_media_cache=self.cache)
        self.assertEqual(result.playlists[0].copied, 1)
        self.assertEqual(result.bytes_to_copy, (self.sources / '0.wav').stat().st_size)
        self.assertEqual(result.completed_media, ())
        self.assertEqual({p: (p.stat().st_ino, p.read_bytes()) for p in self.target.rglob('*') if p.is_file()}, before)
        self.assertFalse(list((self.cache.root / 'transaction-outcomes-v1').glob('*.json')))

    def test_media_eio_stops_device_writes_and_retry_rechecks_completed_audio(self):
        import errno
        import os
        self.run_writer(RockboxExportStream())
        playlist = self.target / 'Playlists/First.m3u8'
        before = playlist.read_bytes(), manifest.read_device_manifest(self.target)
        selected = [replace(self.first, keys=['1', '2'])]
        original = sync.DeviceSession.atomic_copy
        writes = []
        def interrupt(session, source, destination, **kwargs):
            writes.append(destination.name)
            if destination.name == 'Song 2.wav':
                with mock.patch.object(os, 'fsync', side_effect=OSError(errno.EIO, 'device offline')):
                    return original(session, source, destination, **kwargs)
            return original(session, source, destination, **kwargs)
        with mock.patch.object(sync.DeviceSession, 'atomic_copy', interrupt), \
                mock.patch.object(manifest, 'record_export', wraps=manifest.record_export) as publish:
            report = self.run_writer(RockboxExportStream(), selected=selected)
        self.assertEqual(writes, ['Song 1.wav', 'Song 2.wav'])
        self.assertFalse(report.publication_complete)
        self.assertTrue(report.playlists[0].errors)
        self.assertEqual(len(report.completed_media), 1)
        publish.assert_not_called()
        self.assertTrue(report.device_write_interrupted)
        import json
        receipt, = (self.cache.root / 'transaction-outcomes-v1').glob('*.json')
        self.assertEqual(json.loads(receipt.read_bytes())['verified_before_failure'],
                         [list(report.completed_media[0][:3])])
        self.assertEqual(before, (playlist.read_bytes(), manifest.read_device_manifest(self.target)))
        completed = self.target / report.completed_media[0][0].lstrip('/')
        original_bytes = completed.read_bytes()
        with mock.patch.object(sync, '_sha256', wraps=sync._sha256) as digest:
            retry = self.run_writer(RockboxExportStream(), selected=selected)
        self.assertTrue(retry.publication_complete)
        self.assertIn(completed.resolve(), [call.args[0].resolve() for call in digest.call_args_list])
        self.assertEqual(completed.read_bytes(), original_bytes)
        self.assertEqual(retry.playlists[0].copied, 1)
        self.assertFalse(manifest.load(self.target)['files'][report.completed_media[0][0]]['owned'])
        self.assert_playlist('First', 2)

    def test_write_and_close_errors_block_manifest_even_when_target_stays_offline(self):
        import errno
        import os
        self.run_writer(RockboxExportStream())
        playlist = self.target / 'Playlists/First.m3u8'
        baseline = playlist.read_bytes(), manifest.read_device_manifest(self.target)
        for stage, key in (('write', '1'), ('close', '2')):
            with self.subTest(stage=stage):
                fdopen = os.fdopen
                close = os.close
                targets = set()
                attempts = []
                def fail(*args):
                    attempts.append(stage)
                    raise OSError(errno.EIO, 'device offline')
                def opened(fd, mode, *args, **kwargs):
                    out = fdopen(fd, mode, *args, **kwargs)
                    if mode == 'w+b':
                        targets.add(fd)
                        if stage == 'write':
                            out.write = fail
                    return out
                def retire(fd):
                    close(fd)
                    if fd in targets:
                        targets.remove(fd)
                        if stage == 'close':
                            fail()
                with mock.patch.object(os, 'fdopen', opened), mock.patch.object(os, 'close', retire), \
                        mock.patch.object(sync.DeviceSession, 'atomic_write',
                                          side_effect=AssertionError('write after failed copy')):
                    report = self.run_writer(RockboxExportStream(), selected=[replace(self.first, keys=[key])])
                self.assertEqual(attempts, [stage])
                self.assertTrue(report.device_write_interrupted)
                self.assertFalse(report.publication_complete)
                self.assertFalse(report.completed_media)
                self.assertEqual(baseline, (playlist.read_bytes(), manifest.read_device_manifest(self.target)))

    def test_copy_failure_keeps_existing_playlist_and_records_completed_media_only(self):
        self.run_writer(RockboxExportStream())
        old_playlist = (self.target / 'Playlists/First.m3u8').read_bytes()
        old_intention = manifest.load(self.target)['playlists']['first']
        copy = sync.DeviceSession.atomic_copy
        def copying(session, source, destination, **kwargs):
            if Path(destination).name == 'Song 2.wav':
                raise OSError('Generated second-copy failure')
            return copy(session, source, destination, **kwargs)
        with mock.patch.object(sync.DeviceSession, 'atomic_copy', copying):
            report = self.run_writer(RockboxExportStream(), selected=[replace(self.first, keys=['1', '2'])])
        self.assertFalse(report.cancelled)
        self.assertFalse(report.publication_complete)
        self.assertIn('Generated second-copy failure', report.playlists[0].errors[0])
        self.assertEqual((self.target / 'Playlists/First.m3u8').read_bytes(), old_playlist)
        observed = manifest.load(self.target)
        self.assertEqual(observed['playlists']['first'], old_intention)
        self.assertEqual(len(report.completed_media), 1)
        path = report.completed_media[0][0]
        self.assertTrue(observed['files'][path]['owned'])
        self.assertEqual(observed['files'][path]['playlists'], [])

    def test_cancellation_releases_unconsumed_prepared_payload_leases_after_join(self):
        stream = RockboxExportStream()
        ticket = stream.accept()
        event = CancellationEvent()
        held, release = Event(), Event()
        reports = []
        copy = sync.DeviceSession.atomic_copy
        def copying(session, source, destination, **kwargs):
            held.set()
            self.assertTrue(release.wait(5))
            return copy(session, source, destination, **kwargs)
        with mock.patch.object(sync.DeviceSession, 'atomic_copy', copying):
            worker = Thread(target=lambda: reports.append(self.run_writer(stream, event=event)))
            worker.start()
            self.assertTrue(held.wait(5))
            delta = stream.prepare(ticket, self.library, [self.second], self.target, media_cache=self.cache)
            payload = next(iter(delta.prepared.values())).payload
            self.assertTrue(payload.is_file())
            request_cancel(event, CancellationReason.USER_CANCEL)
            release.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertTrue(reports[0].cancelled)
        self.assertTrue(payload.is_file())
        stream.close()
        self.assertFalse(payload.exists())

    def test_rebound_successor_validator_preserves_foreign_manifest_arriving_during_copy(self):
        stream = RockboxExportStream()
        self.addCleanup(stream.close)
        self.run_writer(stream, inputs=_ManifestValidator(self.target, None))
        current = manifest.read_device_manifest(self.target)
        old = (self.target / 'Playlists/First.m3u8').read_bytes()
        ticket = stream.accept()
        stream.prepare(ticket, self.library, [self.second], self.target,
                       media_cache=self.cache, validate_inputs=_ManifestValidator(self.target, current))
        copy = sync.DeviceSession.atomic_copy
        manifest_path = self.target / '.soundbox/manifest.json'
        foreign = b'foreign metadata arriving after successor admission'
        def copying(session, source, destination, **kwargs):
            value = copy(session, source, destination, **kwargs)
            manifest_path.write_bytes(foreign)
            return value
        with mock.patch.object(sync.DeviceSession, 'atomic_copy', copying):
            report = self.run_writer(stream)
        self.assertFalse(report.publication_complete)
        self.assertIn('Captured manifest precondition changed', report.playlists[0].errors[0])
        self.assertEqual(manifest_path.read_bytes(), foreign)
        self.assertEqual((self.target / 'Playlists/First.m3u8').read_bytes(), old)
        self.assertFalse((self.target / 'Playlists/Second.m3u8').exists())
        self.assertNotIn(ticket, stream.published_tickets)
        self.assertEqual(len(report.completed_media), 2)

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
                   artwork=None, inputs=None):
        with operation_scope(event):
            return sync.run(library or self.library, selected or [self.first], self.target,
                layout='flat', concise_playlists=True, dry_run=False,
                rockbox_media_cache=self.cache, _extension_stream=stream,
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
        def writing(session, path, payload):
            if Path(path).suffix == '.m3u8' and not held.is_set():
                held.set()
                self.assertTrue(release.wait(5))
            return write(session, path, payload)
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

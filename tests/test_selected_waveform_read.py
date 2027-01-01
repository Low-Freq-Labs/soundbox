"""Selected cache receipts retain exact bytes, fresh owners and cancellation."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QEventLoop, QObject, QStandardPaths, QTimer, Qt, Slot
import zstandard

from desktop.waveform_preparation import WaveformWorker
from soundbox import track_analysis as analysis


class SelectedWaveformRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.directory).resolve()
        self.audio = self.root / 'generated.wav'
        self.audio.write_bytes(b'Generated source identity; never decoded')
        self.cache = self.root / 'cache'
        self.data = dict(waveform_model=analysis.DETAIL_MODEL,
            height_encoding=analysis.HEIGHT_ENCODING, detail_rate=1000.0,
            detail_minimum_values=b'\x18\xfc' * 1000, detail_maximum_values=b'\xe8\x03' * 1000,
            overview_heights=b'\x00\x40\xff\xff', overview_rgb=b'\x01\x02\x03\x04\x05\x06',
            blue_detail=b'\x40\xff', rgb_detail=b'\xe0\x7c\x03\xfc', three_band=b'\x40\x20\x10\x7f\x60\x50',
            beats=[[1, 317, 120], [2, 817, 120]], cues=[], provenance={'grid': 'rekordbox'})
        self.target = analysis.store(self.cache, 'selected', self.audio, self.data)
        self.assertIsNotNone(self.target)
        self.original = self.target.read_bytes()

    def worker(self, backend=None):
        worker = WaveformWorker(str(self.audio), track_id='selected', track_analysis_dir=self.cache,
                                generation=7, native_backend=backend)
        self.addCleanup(worker.deleteLater)
        return worker

    def test_selected_record_reuses_one_header_and_one_open_for_required_sections(self):
        opened = []
        original_open = Path.open
        def capture(path, *args, **kwargs):
            if path == self.target:opened.append(args[0] if args else kwargs.get('mode', 'r'))
            return original_open(path, *args, **kwargs)
        with mock.patch.object(Path, 'open', capture), mock.patch.object(analysis.json, 'loads', wraps=json.loads) as parses:
            with analysis.manifest_parse_session(), analysis.selected_record_read(self.cache, 'selected', self.audio) as receipt:
                self.assertIsNotNone(analysis.load_manifest(self.cache, 'selected', self.audio))
                handle = receipt._handle
                self.assertIsNotNone(analysis.load_overview(self.cache, 'selected', self.audio))
                self.assertIsNotNone(analysis.load_detail(self.cache, 'selected', self.audio, include_spectral=False))
                self.assertFalse(handle.closed)
            self.assertTrue(handle.closed)
            self.assertEqual(parses.call_count, 1)
        self.assertEqual(opened, ['rb'])
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_selected_record_preserves_exact_manifest_overview_detail_bytes(self):
        expected = (analysis.load_manifest(self.cache, 'selected', self.audio),
                    analysis.load_overview(self.cache, 'selected', self.audio),
                    analysis.load_detail(self.cache, 'selected', self.audio, include_spectral=False))
        with analysis.selected_record_read(self.cache, 'selected', self.audio):
            actual = (analysis.load_manifest(self.cache, 'selected', self.audio),
                      analysis.load_overview(self.cache, 'selected', self.audio),
                      analysis.load_detail(self.cache, 'selected', self.audio, include_spectral=False))
        self.assertEqual(actual, expected)
        for key in ('range_min_mips', 'range_max_mips'):
            self.assertEqual([hashlib.sha256(value).digest() for value in actual[2]['_audio_detail'][key]],
                             [hashlib.sha256(value).digest() for value in expected[2]['_audio_detail'][key]])

    def test_selected_record_rejects_atomic_cache_replacement(self):
        with self.assertRaisesRegex(analysis.SelectedRecordChanged, 'cache changed'):
            with analysis.selected_record_read(self.cache, 'selected', self.audio):
                self.assertIsNotNone(analysis.load_manifest(self.cache, 'selected', self.audio))
                replacement = self.target.with_suffix('.replacement')
                replacement.write_bytes(self.original)
                os.replace(replacement, self.target)
                self.assertIsNone(analysis.load_overview(self.cache, 'selected', self.audio))

    def test_selected_record_rejects_source_drift(self):
        with self.assertRaisesRegex(analysis.SelectedRecordChanged, 'Audio changed'):
            with analysis.selected_record_read(self.cache, 'selected', self.audio):
                self.assertIsNotNone(analysis.load_manifest(self.cache, 'selected', self.audio))
                self.audio.write_bytes(self.audio.read_bytes() + b'changed source')
                self.assertIsNone(analysis.load_detail(self.cache, 'selected', self.audio))

    def test_selected_worker_reopens_equivalent_record_once_before_upload(self):
        uploads = []
        class Backend:
            def set_complete_analysis(self, overview, detail, generation):
                uploads.append(generation)
                return True, True
        for mode in ('before', 'after', 'music', 'again', 'partial', 'transient', 'upload',
                     'detected', 'cue-meta', 'detected-meta', 'overlay-drift', 'provenance-drift',
                     'confirmed-empty', 'changed-cue', 'reverse', 'fingerprint', 'missing'):
            with self.subTest(mode=mode):
                self.target.write_bytes(self.original)
                if mode == 'reverse':
                    analysis.store(self.cache, 'selected', self.audio, analysis.with_imported_cues(self.data, []))
                uploads.clear()
                signals = []
                worker = self.worker(Backend())
                detected = mode in ('detected', 'detected-meta', 'overlay-drift')
                if detected:
                    from soundbox import analysis as detection
                    analysis.store(self.cache, 'selected', self.audio, dict(self.data, provenance={'owner':'soundbox'}))
                    worker.detected_analysis = dict(engine=detection.ENGINE, path=str(self.audio),
                        sha256=hashlib.sha256(self.audio.read_bytes()).hexdigest(), size=self.audio.stat().st_size,
                        epoch=detection.identity(self.audio.stat()), duration=16, beats=[[1,125,120],[2,625,120]],
                        bpm=120, key='8B', key_name='C', first_cue=125)
                worker.transient_analysis = mode == 'transient'
                worker.manifest_ready.connect(lambda *_: signals.append('manifest'))
                worker.overview_ready.connect(lambda *_: signals.append('overview'))
                worker.detail_ready.connect(lambda *_: signals.append('detail'))
                count = 0
                def replace():
                    nonlocal count
                    count += 1
                    replacement = self.target.with_suffix('.new')
                    if mode == 'missing':
                        self.target.rename(replacement)
                    elif mode in ('cue-meta', 'detected-meta', 'overlay-drift', 'provenance-drift'):
                        if mode == 'overlay-drift':
                            worker.detected_analysis['first_cue'] = None
                        if mode == 'provenance-drift':
                            changed = dict(self.data, provenance={'grid':'soundbox-manual'})
                            analysis.store(self.cache, 'selected', self.audio, changed)
                        self.assertTrue(analysis.update_imported_cues(self.cache, 'selected', self.audio, []))
                    elif mode == 'detected':
                        changed = analysis.with_imported_cues(dict(self.data, provenance={'owner':'soundbox'}), [])
                        analysis.store(self.cache, 'selected', self.audio, changed)
                    elif mode in ('confirmed-empty', 'changed-cue', 'fingerprint'):
                        cues = [{'position': 417}] if mode == 'changed-cue' else []
                        changed = analysis.with_imported_cues(self.data, cues)
                        if mode == 'fingerprint':
                            changed['cue_import']['fingerprint'] = '0' * 64
                        analysis.store(self.cache, 'selected', self.audio, changed)
                    elif mode == 'music':
                        changed = dict(self.data, beats=[[1, 357, 120], [2, 857, 120]])
                        analysis.store(self.cache, 'selected', self.audio, changed)
                    else:
                        replacement.write_bytes(self.original[:-1] if mode == 'partial' else self.original)
                        os.replace(replacement, self.target)

                name = 'load_manifest' if mode == 'before' else 'load_overview'
                read = getattr(analysis, name)
                def interleave(*args, **kwargs):
                    value = read(*args, **kwargs)
                    if mode != 'upload' and (not count or mode == 'again'):
                        replace()
                    return value
                if mode == 'upload':
                    worker.native_backend.set_complete_analysis = lambda *args: (
                        replace() or Backend().set_complete_analysis(*args))
                with mock.patch.object(analysis, name, side_effect=interleave), \
                        mock.patch.object(analysis, 'analyze_soundfile') as decode:
                    worker.run()
                decode.assert_not_called()
                self.assertEqual(count, 2 if mode == 'again' else 1)
                complete = mode in ('before', 'after', 'confirmed-empty', 'cue-meta', 'detected', 'detected-meta')
                if detected:
                    self.assertEqual([c['position_ms'] for c in worker._loaded_manifest['cues']], [125])
                if mode == 'confirmed-empty':
                    reopened = analysis.load_manifest(self.cache, 'selected', self.audio)
                    self.assertEqual(worker._loaded_manifest, reopened)
                    self.assertFalse(analysis.imported_cues_need_sync(self.cache, 'selected', self.audio, []))
                self.assertEqual(signals, ['manifest','overview','detail'] if complete else ['manifest'])
                self.assertEqual(uploads, [7] if complete or mode == 'upload' else [])
                self.assertEqual(worker.surface_ready, complete)
                self.assertEqual(bool(worker.error), not complete)

    def test_selected_record_rejects_corrupt_selected_section(self):
        _magic, length = analysis._HEADER.unpack(self.original[:8])
        manifest = json.loads(self.original[8:8 + length])
        corrupted = bytearray(self.original)
        corrupted[8 + length + manifest['sections']['overview_rgb']['offset']] ^= 0xff
        self.target.write_bytes(corrupted)
        with analysis.selected_record_read(self.cache, 'selected', self.audio):
            self.assertIsNotNone(analysis.load_manifest(self.cache, 'selected', self.audio))
            self.assertIsNone(analysis.load_overview(self.cache, 'selected', self.audio))

    def _join_selected(self, worker, timeout_ms=15000):
        if not worker.wait(timeout_ms):
            worker.requestInterruption()
            worker.wait()
            self.fail('Selected preparation timed out')

    def test_bulk_timeout_joins_selected_before_cleanup(self):
        started, release = Event(), Event()
        observations = []
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            source = Path(folder) / 'pending.wav'
            source.write_bytes(b'Generated timeout fixture')

            class DelayedSelection(WaveformWorker):
                def run(self):
                    started.set()
                    release.wait(5)
                    observations.append((self.isInterruptionRequested(), source.exists()))

                def requestInterruption(self):
                    super().requestInterruption()
                    release.set()

            worker = DelayedSelection(str(source), track_id='pending', track_analysis_dir=self.cache)
            worker.start()
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaisesRegex(AssertionError, 'Selected preparation timed out'):
                    self._join_selected(worker, timeout_ms=1)
                self.assertTrue(worker.wait(0))
                self.assertEqual(observations, [(True, True)])
            finally:
                release.set()
                worker.wait()
        self.assertFalse(source.exists())

    def test_bulk_fill_confirms_empty_cues_during_selected_load(self):
        from desktop.workers import WaveformFillWorker
        from tests.test_pcm_endpoint import wave_bytes

        audio = self.root / 'missing-cache.wav'
        original = wave_bytes(3 * 48000, 48000, bits=16)
        audio.write_bytes(original)
        track = SimpleNamespace(track_id='2', path=audio, source_cues=[], bpm='0')
        fill = WaveformFillWorker(SimpleNamespace(tracks_by_id={'2': track}), self.cache)
        selected = WaveformWorker(str(audio), track_id='2', track_analysis_dir=self.cache)
        selected.setStackSize(fill.STACK_BYTES)
        ready, published = Event(), Event()
        events, order, planned = [], [], []

        def hold_manifest(_path, _generation, data):
            events.append(('manifest', data['cue_import']))
            ready.set()
            order.append(published.wait(15))

        def start_selected(count):
            # The bulk pass already discovered a missing record. Let selection
            # publish first, then replace it before the selected overview read.
            planned.append(count)
            selected.start()
            order.append(ready.wait(15))

        selected.manifest_ready.connect(hold_manifest, Qt.DirectConnection)
        selected.overview_ready.connect(lambda *_: events.append('overview'), Qt.DirectConnection)
        selected.detail_ready.connect(lambda *_: events.append('detail'), Qt.DirectConnection)
        fill.tasks_ready.connect(start_selected, Qt.DirectConnection)
        try:
            fill.run()
        finally:
            published.set()
            self._join_selected(selected)
        self.assertEqual(planned, [1])
        self.assertEqual(order, [True, True])
        self.assertEqual(events, [('manifest', {}), 'overview', 'detail'])
        self.assertTrue(selected.surface_ready, selected.error)
        self.assertFalse(selected.error)
        current = analysis.load_manifest(self.cache, '2', audio)
        self.assertEqual(current['cue_import'], analysis.with_imported_cues({}, [])['cue_import'])
        self.assertEqual(selected._loaded_manifest, current)
        self.assertEqual(audio.read_bytes(), original)

    def test_standalone_reads_keep_fresh_identity_and_replacement_checks(self):
        with analysis.manifest_parse_session():
            self.assertEqual(analysis.load_manifest(self.cache, 'selected', self.audio)['beats'], self.data['beats'])
            updated = {**deepcopy(self.data), 'beats': [[1, 321, 120]]}
            self.assertIsNotNone(analysis.store(self.cache, 'selected', self.audio, updated))
            self.assertEqual(analysis.load_manifest(self.cache, 'selected', self.audio)['beats'], updated['beats'])
            self.audio.write_bytes(b'new source identity')
            self.assertIsNone(analysis.load_manifest(self.cache, 'selected', self.audio))

    def test_cancel_between_sections_retires_without_upload_or_publication(self):
        worker = self.worker(mock.Mock())
        cancelled = False
        decompresses = []
        decoder = zstandard.ZstdDecompressor
        class StopAfterFirstSection:
            def __init__(self):self.inner = decoder()
            def decompress(self, raw, **options):
                nonlocal cancelled
                result = self.inner.decompress(raw, **options)
                decompresses.append(len(result)); cancelled = True
                return result
        visible = []
        worker.overview_ready.connect(lambda *_: visible.append('overview'))
        worker.detail_ready.connect(lambda *_: visible.append('detail'))
        with mock.patch.object(worker, 'isInterruptionRequested', side_effect=lambda: cancelled), \
                mock.patch.object(zstandard, 'ZstdDecompressor', StopAfterFirstSection):
            worker._load_stages()
        self.assertEqual(len(decompresses), 1)
        self.assertEqual(visible, [])
        self.assertFalse(worker.surface_ready)
        worker.native_backend.set_complete_analysis.assert_not_called()

    def test_current_manifest_reused_without_followup_header_read(self):
        worker = self.worker()
        with mock.patch.object(analysis, 'load_manifest', wraps=analysis.load_manifest) as manifests, \
                mock.patch.object(analysis, 'analyze_soundfile', side_effect=AssertionError('Warm cache decoded')):
            worker.run()
        self.assertEqual(manifests.call_count, 1)
        self.assertTrue(worker.surface_ready)
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_manifest_queued_delivery_preserves_prepared_identity_and_private_maps(self):
        from soundbox.grid_presentation import prepare_grid_geometry
        from soundbox.mutation_domain import FrozenList
        data = {**self.data, 'beats': [[index % 4 + 1, index * 500, 120] for index in range(2300)],
                'cues': [{'kind': 'memory', 'position_ms': 317}]}
        analysis.store(self.cache, 'selected', self.audio, data)
        class CapturedWorker(WaveformWorker):
            def _prepare_prep_manifest(self, manifest, observed_audio):
                self.prepared = super()._prepare_prep_manifest(manifest, observed_audio)
                self.geometry = prepare_grid_geometry(self.prepared['beats'])
                return self.prepared
        worker = CapturedWorker(str(self.audio), analysis_path='/synthetic/no-preview',
            track_id='selected', track_analysis_dir=self.cache, generation=9)
        self.addCleanup(worker.deleteLater)
        received = []
        loop = QEventLoop()
        class Receiver(QObject):
            @Slot(str, int, object)
            def manifest(self, _path, _generation, payload):
                local = dict(payload)
                local['_beat_times'] = prepare_grid_geometry(local['beats']).times
                local['_display_columns'] = ['GUI-owned only']
                received.append((payload, local))
                loop.quit()
        receiver = Receiver()
        worker.manifest_ready.connect(receiver.manifest, Qt.QueuedConnection)
        worker.start()
        self.assertTrue(worker.wait(2000))
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(2000)
        loop.exec()
        deadline.stop()
        self.assertEqual(len(received), 1)
        published, local = received[0]
        self.assertIs(type(published['beats']), FrozenList)
        self.assertIs(published['beats'], worker.prepared['beats'])
        self.assertIs(local['_beat_times'], worker.geometry.times)
        self.assertNotIn('_beat_times', published)
        self.assertNotIn('_display_columns', worker.prepared)
        published['cues'][0]['position_ms'] = 999
        self.assertEqual(worker.prepared['cues'][0]['position_ms'], 317)

    def test_cache_created_after_initial_miss_keeps_imported_cues_during_cook(self):
        self.target.unlink()
        worker = self.worker()
        load_stages = worker._load_stages
        cues = [{'kind': 'memory', 'position_ms': 317}]
        def publish_after_miss(cache_dir):
            result = load_stages(cache_dir)
            if not any(result):
                imported = analysis.with_imported_cues(self.data, cues)
                analysis.store(self.cache, 'selected', self.audio, imported)
            return result
        with mock.patch.object(worker, '_load_stages', side_effect=publish_after_miss), \
                mock.patch.object(analysis, 'analyze_soundfile', return_value=self.data):
            worker.run()
        final = analysis.load_manifest(self.cache, 'selected', self.audio)
        self.assertEqual(final['cue_import']['source'], 'rekordbox-db')
        self.assertEqual(final['cues'], cues)
        self.assertEqual(worker.error, '')

    def test_legacy_native_detail_refusal_does_not_publish_ready_surface(self):
        class LegacyBackend:
            def set_overview(self, _data, _generation):
                return True
            def set_audio_detail(self, _data, _generation):
                return False
        worker = self.worker(LegacyBackend())
        visible = []
        worker.overview_ready.connect(lambda *_: visible.append('overview'))
        worker.detail_ready.connect(lambda *_: visible.append('detail'))
        self.assertEqual(worker._load_stages(), (True, True, True))
        self.assertFalse(worker.surface_ready)
        self.assertEqual(visible, [])

    def test_failed_refresh_keeps_resident_manifest_instead_of_publishing_empty(self):
        resident = {}
        initial = self.worker()
        initial.manifest_ready.connect(lambda _path, _generation, data: resident.update(manifest=data))
        initial.run()
        original = resident['manifest']
        self.assertTrue(initial.surface_ready)
        refresh = self.worker()
        refresh.manifest_ready.connect(lambda _path, _generation, data: resident.update(manifest=data))
        with mock.patch.object(refresh, '_load_stages', side_effect=analysis.SelectedRecordChanged('Audio changed')):
            refresh.run()
        self.assertIs(resident['manifest'], original)
        self.assertEqual(refresh.error, 'Audio changed')
        self.assertFalse(refresh.surface_ready)

    def test_transient_selected_record_drift_is_reported_without_recooking(self):
        worker = self.worker()
        worker.transient_analysis = True
        published = []
        worker.manifest_ready.connect(lambda *_: published.append('manifest'))
        with mock.patch.object(worker, '_load_stages', side_effect=analysis.SelectedRecordChanged('Cache changed')), \
                mock.patch.object(worker, '_run', side_effect=AssertionError('A drifted load must not recook')):
            worker.run()
        self.assertEqual(worker.error, 'Cache changed')
        self.assertEqual(published, [])
        self.assertFalse(worker.surface_ready)

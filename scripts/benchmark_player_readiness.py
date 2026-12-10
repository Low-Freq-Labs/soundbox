"""Isolated production-player workloads, with complete readiness and natural GC.

Corpus generation/encoding runs in the parent, outside the measured child. No
live library, personal services, device discovery or audible playback is used.
Presentation counts are an observation after complete upload, not a timestamp
of the first pixel; native pixel captures belong in a separate correctness run.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CODECS = ('wav', 'mp3', 'aac', 'alac')
MODES = ('BLUE', 'RGB', '3BAND')
CUES = [dict(kind='hot', slot=0, position_ms=1000),
        dict(kind='memory', slot=0, position_ms=2000)]
PHASES = ('manifest-ready', 'cues-grid-visible', 'first-colored-overview',
          'ultra-detail-promoted', 'complete-waveform-ready')


class LoadFailure(RuntimeError):
    """Retain the actual failed observation; never turn it into a fast success."""
    def __init__(self, message, sample):
        super().__init__(message)
        self.sample = sample


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require_number(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('Invalid measurement: ' + name)


def case_plan(ids, runs):
    """First process use, actual unique misses, repeated hits and unique hits."""
    if len(ids) < 2 or len(set(ids)) != len(ids) or runs < 1:
        raise ValueError('At least two unique identities and positive repeats required')
    return [('first-cache-miss', ids[0]),
            *[('repeated-cache-hit', ids[0]) for _ in range(runs)],
            *[('unique-cache-miss', identity) for identity in ids[1:]],
            *[('alternating-cache-hit', ids[index % 2]) for index in range(runs)],
            *[('unique-cache-hit', identity) for identity in ids]]


def load_owner_matches(player, identity, source, generation):
    """A same-path fade still belongs to the preceding accepted generation."""
    return (player.current_track() == identity and player._src_path == str(source)
            and player._analysis_generation == generation)


def validate_sample(sample):
    for name in ('request_return_ms', 'track_ready_ms', 'decoder_header_ms',
                 'complete_waveform_ms', 'presentation_observed_ms', 'settled_ms',
                 'max_event_gap_ms', 'rss_before_bytes', 'rss_peak_bytes', 'rss_settled_bytes'):
        require_number(sample.get(name), name)
    if not all(sample.get(name) is True for name in (
            'waveform_ready', 'workers_joined', 'identity_matches', 'cue_positions_match',
            'transport_matches', 'presentation_observed')):
        raise ValueError('Incomplete or wrong-owner player readiness')
    if (sample.get('errors') != [] or sample.get('native_cue_count') != len(CUES)
            or sample.get('overview_count', 0) <= 0 or sample.get('detail_count', 0) <= 0
            or sample.get('audio_duration_ms', 0) <= 0):
        raise ValueError('Missing native surfaces, cues or decoder header')
    if (sample['complete_waveform_ms'] > sample['track_ready_ms']
            or sample['presentation_observed_ms'] < sample['complete_waveform_ms']
            or sample['settled_ms'] < max(sample['track_ready_ms'], sample['decoder_header_ms'],
                                           sample['presentation_observed_ms'])
            or sample['rss_peak_bytes'] < max(sample['rss_before_bytes'], sample['rss_settled_bytes'])):
        raise ValueError('Inconsistent readiness or memory observations')
    if sample.get('autoplay'):
        require_number(sample.get('playing_observed_ms'), 'playing_observed_ms')
        if sample['playing_observed_ms'] < sample['complete_waveform_ms']:
            raise ValueError('Playback preceded the complete surface')
    if not sample.get('reused_complete_before_request'):
        events = sample.get('phases', {})
        if any(name not in events for name in PHASES):
            raise ValueError('Missing complete load-phase ledger')
        for name, value in events.items():
            require_number(value, name)


class ResidentMemory:
    """Cheap process RSS observation; no subprocess or file reads on the heartbeat."""
    def __init__(self):
        class TimeValue(ctypes.Structure):
            _fields_ = [('seconds', ctypes.c_int), ('microseconds', ctypes.c_int)]

        class TaskInfo(ctypes.Structure):
            _fields_ = [('virtual', ctypes.c_uint64), ('resident', ctypes.c_uint64),
                        ('maximum', ctypes.c_uint64), ('user', TimeValue), ('system', TimeValue),
                        ('policy', ctypes.c_int), ('suspend_count', ctypes.c_int)]

        self.info = TaskInfo()
        self.library = ctypes.CDLL(None)
        self.task = ctypes.c_uint.in_dll(self.library, 'mach_task_self_').value
        self.library.task_info.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_void_p,
                                          ctypes.POINTER(ctypes.c_uint)]
        self.library.task_info.restype = ctypes.c_int

    def __call__(self):
        count = ctypes.c_uint(ctypes.sizeof(self.info) // ctypes.sizeof(ctypes.c_uint))
        if self.library.task_info(self.task, 20, ctypes.byref(self.info), ctypes.byref(count)):
            raise RuntimeError('Resident-memory observation failed')
        return int(self.info.resident)


def prepare_corpus(root, codecs, seconds, unique_tracks):
    from scripts.benchmark_finishing import generated_wav
    spec = dict(codecs=list(codecs), seconds=seconds, unique_tracks=unique_tracks,
                sample_rate=44100, channels=2, sparse=False)
    manifest_path = root / 'corpus.json'
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if manifest.get('spec') != spec:
            raise ValueError('Existing generated corpus has another specification')
        validate_corpus(root, manifest)
        return manifest
    if root.exists() and any(root.iterdir()):
        raise ValueError('New corpus requires an empty private directory')
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    started = time.perf_counter()
    for index in range(unique_tracks):
        wav = root / f'generated-{index:03}.wav'
        facts = generated_wav(wav, seconds, sample_rate=44100, channels=2,
                              amplitude=4000 + index * 79)
        for codec in codecs:
            target = wav if codec == 'wav' else root / f'generated-{index:03}-{codec}.{"mp3" if codec == "mp3" else "m4a"}'
            if codec == 'mp3':
                subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin',
                                '-i', str(wav), '-c:a', 'libmp3lame', '-b:a', '192k', str(target)], check=True)
            elif codec in ('aac', 'alac'):
                subprocess.run(['/usr/bin/afconvert', '-f', 'm4af', '-d', codec,
                                str(wav), str(target)], check=True, capture_output=True)
            rows.append(dict(id=f'{codec}-{index:03}', codec=codec, index=index,
                             file=target.name, sha256=digest(target), bytes=target.stat().st_size,
                             expected_duration_ms=facts['duration_ms']))
    manifest = dict(schema=1, scope='generated-nonsparse-offline-audio', spec=spec, rows=rows,
                    generation_ms=(time.perf_counter() - started) * 1000)
    validate_corpus(root, manifest)
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def validate_corpus(root, manifest):
    if manifest.get('schema') != 1 or manifest.get('scope') != 'generated-nonsparse-offline-audio':
        raise ValueError('Only this generated offline corpus is admitted')
    root = Path(root).resolve(strict=True)
    if root.parts[1].casefold() in ('volumes', 'dev'):
        raise ValueError('Live device roots are forbidden')
    spec = manifest['spec']
    expected = {(codec, index) for codec in spec['codecs'] for index in range(spec['unique_tracks'])}
    rows = manifest.get('rows', [])
    if len(rows) != len(expected) or {(row['codec'], row['index']) for row in rows} != expected:
        raise ValueError('Generated corpus is incomplete or ambiguous')
    if len({row['id'] for row in rows}) != len(rows):
        raise ValueError('Generated track identities are ambiguous')
    for row in rows:
        target = root / row['file']
        if (Path(row['file']).name != row['file'] or target.is_symlink()
                or not target.is_file() or target.stat().st_size != row['bytes']
                or digest(target) != row['sha256']):
            raise ValueError('Generated audio changed or redirected')
    return manifest


def wait_until(app, predicate, timeout_ms):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    timer = QTimer()
    deadline = QTimer()
    deadline.setSingleShot(True)
    expired = False
    def tick():
        if predicate():loop.quit()
    def timeout():
        nonlocal expired
        expired = True
        loop.quit()
    timer.timeout.connect(tick)
    deadline.timeout.connect(timeout)
    timer.start(2)
    deadline.start(timeout_ms)
    try:
        if not predicate():loop.exec()
        if expired:raise RuntimeError('Isolated readiness wait timed out')
    finally:
        timer.stop()
        deadline.stop()


def measure(player, row, source, request, memory, timeout_ms, *, autoplay=False, qt_paint=None,
            reuse_allowed=False):
    from PySide6.QtCore import QEventLoop, QTimer
    sample = dict(id=row['id'], autoplay=autoplay, errors=[], phases={}, gc=[])
    sample['rss_before_bytes'] = memory()
    sample['rss_peak_bytes'] = sample['rss_before_bytes']
    reused = reuse_allowed and player.current_track() == row['id'] and player._waveform_ready
    sample['reused_complete_before_request'] = reused
    sample['analysis_generation_before'] = player._analysis_generation
    expected_generation = player._analysis_generation + (0 if reused else 1)
    sample['expected_generation'] = expected_generation
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(2)
    deadline = QTimer()
    deadline.setSingleShot(True)
    started = time.perf_counter()
    previous = started
    max_gap = 0.0
    complete_count = None
    expired = False

    def elapsed():return (time.perf_counter() - started) * 1000
    def matches():return load_owner_matches(player, row['id'], source, expected_generation)
    def phase(name, _internal):
        nonlocal complete_count
        if not matches():return
        sample['phases'].setdefault(name, elapsed())
        if name == 'complete-waveform-ready':
            sample.setdefault('complete_waveform_ms', elapsed())
            complete_count = player.player.diagnostic_display_stats()[0]
            # A paused first frame may already have presented before the GUI
            # receives the worker's completion. Request one explicit dirty
            # frame, rather than wait forever for an idle display link.
            player.player.request_display()
    def ready():
        if matches():sample.setdefault('track_ready_ms', elapsed())
    def failed(message):
        sample['errors'].append(str(message))
        loop.quit()
    def collected(kind, info):
        sample['gc'].append(dict(event=kind, generation=info['generation'], elapsed_ms=elapsed()))
    def tick():
        nonlocal previous, max_gap, complete_count
        now = time.perf_counter()
        max_gap = max(max_gap, (now - previous) * 1000)
        previous = now
        sample['rss_peak_bytes'] = max(sample['rss_peak_bytes'], memory())
        if not matches():return
        if player.player.duration() > 0:sample.setdefault('decoder_header_ms', elapsed())
        if player.is_playing():sample.setdefault('playing_observed_ms', elapsed())
        if reused and player._waveform_ready:
            sample.setdefault('complete_waveform_ms', 0.0)
            sample.setdefault('track_ready_ms', 0.0)
            if complete_count is None:
                complete_count = player.player.diagnostic_display_stats()[0]
                player.player.request_display()
        if complete_count is not None and player.player.diagnostic_display_stats()[0] > complete_count:
            sample.setdefault('presentation_observed_ms', elapsed())
        if (all(name in sample for name in ('track_ready_ms', 'decoder_header_ms', 'presentation_observed_ms'))
                and not player._waveform_tasks.pending and (player.is_playing() if autoplay else not player.is_playing())):
            sample['settled_ms'] = elapsed()
            loop.quit()
    def timeout():
        nonlocal expired
        expired = True
        loop.quit()
    player.load_diagnostic.connect(phase)
    player.track_ready.connect(ready)
    player.playback_error.connect(failed)
    timer.timeout.connect(tick)
    deadline.timeout.connect(timeout)
    gc.callbacks.append(collected)
    try:
        timer.start()
        deadline.start(timeout_ms)
        request()
        sample['request_return_ms'] = elapsed()
        if not sample['errors']:loop.exec()
        if expired:raise RuntimeError('Complete selected-track load timed out: ' + row['id'])
        if qt_paint is not None:
            paint_started = time.perf_counter()
            if qt_paint().isNull():raise RuntimeError('Qt paint proxy is empty')
            sample['qt_paint_proxy_ms'] = (time.perf_counter() - paint_started) * 1000
        sample.update(max_event_gap_ms=max_gap, rss_settled_bytes=memory(),
            waveform_ready=player._waveform_ready, workers_joined=not bool(player._waveform_tasks.pending),
            identity_matches=matches(), cue_positions_match=player.wave._cues == CUES,
            transport_matches=player.is_playing() == autoplay, presentation_observed='presentation_observed_ms' in sample,
            native_cue_count=player.player.diagnostic_cue_marker_count(),
            overview_count=player.player.diagnostic_analysis_shape()[0],
            detail_count=player.player.diagnostic_detail_shape()[0],
            audio_duration_ms=player.player.duration(), load_generation=player._analysis_generation,
            native_detail_bytes=player.player.diagnostic_audio_detail_buffer_bytes(),
            native_detail_mips=player.player.diagnostic_audio_detail_mip_count(),
            underruns=player.player.diagnostic_underruns())
        sample['rss_peak_bytes'] = max(sample['rss_peak_bytes'], sample['rss_settled_bytes'])
        validate_sample(sample)
        return sample
    except Exception as error:
        sample['failure'] = str(error)
        sample['elapsed_at_failure_ms'] = elapsed()
        sample['failure_state'] = dict(current_track=player.current_track(),
            waveform_ready=player._waveform_ready, pending_workers=player._waveform_tasks.pending,
            duration_ms=player.player.duration(), overview=player.player.diagnostic_analysis_shape(),
            detail=player.player.diagnostic_detail_shape(), presentations=player.player.diagnostic_display_stats()[0])
        raise LoadFailure(str(error), sample) from error
    finally:
        gc.callbacks.remove(collected)
        timer.stop()
        deadline.stop()
        player.load_diagnostic.disconnect(phase)
        player.track_ready.disconnect(ready)
        player.playback_error.disconnect(failed)


def run_child(args, corpus):
    from scripts.benchmark_finishing import qt_environment
    from scripts.build_composition import source_fingerprint
    from scripts.profile_player import offline_cache
    from scripts.check_fixtures import waveform_reference
    from desktop.native_deck import native_library_path
    from desktop.player import PlayerBar
    from soundbox.track_analysis import cache_path
    from PySide6.QtCore import QCoreApplication, QEvent
    source_before = source_fingerprint()
    memory = ResidentMemory()
    report = dict(schema=1, source_sha256=source_before, probe_sha256=digest(__file__),
        native_sha256=digest(native_library_path()), python=platform.python_version(), mode=args.child,
        corpus_sha256=digest(args.corpus_dir / 'corpus.json'), main_window=args.main_window,
        parent_corpus_generation_excluded=True, natural_gc=True, samples=[])
    with tempfile.TemporaryDirectory(prefix='soundbox-player-readiness-child-') as directory:
        area = Path(directory)
        cache = area / 'waveforms'
        pinned_id, pinned_source = offline_cache(cache)
        pinned_before = digest(cache_path(cache, pinned_id))
        with qt_environment(area) as app, ExitStack() as guards:
            window = None
            rows = {row['id']: row for row in corpus['rows']}
            if args.main_window:
                from desktop.app import MainWindow
                from desktop.browser_preparation import presentation_ready
                from soundbox.library import Library, Track
                from soundbox.providers import Providers
                guards.enter_context(mock.patch.object(MainWindow, '_refresh_devices'))
                guards.enter_context(mock.patch('soundbox.rekordbox_db.load_live',
                    side_effect=AssertionError('Live sources forbidden in the player probe')))
                window = MainWindow(providers=Providers('public'), isolated_dir=area / 'data')
                tracks = {identity: Track(identity, identity, 'Generated',
                    (args.corpus_dir / row['file']).as_uri(), source_cues=list(CUES))
                    for identity, row in rows.items()}
                window.lib = Library(tracks, [], area / 'source-disabled.db', source_kind='cache')
                window._apply_loaded_library()
                window._show_collection()
                window.resize(1200, 800)
                window.show()
                wait_until(app, lambda: presentation_ready(window), args.timeout_ms)
                player = window.player_bar
            else:
                player = PlayerBar(waveform_mode=args.child)
                player.resize(1200, 190)
                player.show()
            player.set_waveform_mode(args.child)
            player.track_analysis_dir = cache
            player._deck_volume = 0.0
            player.audio.setVolume(0.0)
            if not player.player.is_native:raise RuntimeError('Native player is required')
            surface = window if window is not None else player
            surface.move(80, 80)
            surface.show()
            surface.raise_()
            surface.activateWindow()
            app.processEvents()
            wait_until(app, lambda: surface.windowHandle() is not None
                       and surface.windowHandle().isExposed(), args.timeout_ms)
            presentations_before = player.player.diagnostic_display_stats()[0]
            player.player.request_display()
            wait_until(app, lambda: player.player.diagnostic_display_stats()[0] > presentations_before,
                       args.timeout_ms)
            report['presentation_preflight'] = dict(exposed=True, explicit_empty_dirty_frame=True,
                native_presentation_prepared_before_media_timing=True)
            report['case_limit'] = args.case_limit
            report['rss_before_workload_bytes'] = memory()
            cache_witnesses = {}
            try:
                for codec in corpus['spec']['codecs']:
                    identities = [row['id'] for row in corpus['rows'] if row['codec'] == codec]
                    for label, identity in case_plan(identities, args.runs):
                        if args.case_limit and len(report['samples']) >= args.case_limit:break
                        row = rows[identity]
                        source = args.corpus_dir / row['file']
                        target = cache_path(cache, identity)
                        cache_before = target.exists()
                        def request(row=row, source=source):
                            if window is None:
                                player.play_track(row['id'], source, autoplay=args.autoplay,
                                                  cues=list(CUES), force_reload=True)
                            else:
                                window._open_track(window.lib.tracks_by_id[row['id']], autoplay=args.autoplay)
                        print(json.dumps(dict(event='request', case=label, id=identity)), flush=True)
                        sample = measure(player, row, source, request, memory, args.timeout_ms,
                                         autoplay=args.autoplay,
                                         reuse_allowed=window is not None,
                                         qt_paint=window.grab if window is not None and args.qt_paint else
                                         player.grab if args.qt_paint else None)
                        if label.endswith('cache-hit') and not cache_before:
                            raise RuntimeError('A supposed warm case had no cached record')
                        sample.update(case=label, codec=codec, cache_before=cache_before)
                        report['samples'].append(sample)
                        print(json.dumps(dict(event='complete', case=label, id=identity,
                            settled_ms=sample['settled_ms'], max_event_gap_ms=sample['max_event_gap_ms'])), flush=True)
                        if identity not in cache_witnesses:cache_witnesses[identity] = digest(target)
                if window is None and not args.case_limit:
                    row = dict(id=pinned_id)
                    pinned = measure(player, row, pinned_source,
                        lambda: player.play_track(pinned_id, pinned_source, autoplay=args.autoplay,
                            cues=list(CUES), force_reload=True), memory, args.timeout_ms, autoplay=args.autoplay)
                    pinned.update(case='protected-mp3-cache-hit', codec='mp3', cache_before=True)
                    report['samples'].append(pinned)
                report['rss_before_shutdown_bytes'] = memory()
                if any(digest(cache_path(cache, identity)) != sha for identity, sha in cache_witnesses.items()):
                    raise RuntimeError('A warm load rewrote a completed waveform record')
                if digest(cache_path(cache, pinned_id)) != pinned_before:
                    raise RuntimeError('Pinned cache changed')
            except Exception as error:
                if isinstance(error, LoadFailure):report['samples'].append(error.sample)
                report['failure'] = str(error)
                args.out.write_text(json.dumps(report, indent=2) + '\n')
                raise
            finally:
                if window is not None:
                    window.shutdown()
                    window.close()
                    window.deleteLater()
                else:
                    player.shutdown()
                    player.close()
                    player.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                app.processEvents()
            report['rss_after_joined_shutdown_bytes'] = memory()
        waveform_reference()
    validate_corpus(args.corpus_dir, corpus)
    report.update(source_sha256_after=source_fingerprint(), inputs_unchanged=True,
        probe_sha256_after=digest(__file__),
        protected_fixture_unchanged=True, workers_joined=True, audible_playback=False,
        limits=['Fresh process/empty disposable waveform cache; OS disk cache is not flushed.',
                'Decoder header is not ring priming; PLAYING is a polled transport observation, not physical audio.',
                'An explicit post-complete dirty frame bounds the presentation proxy; this is not a generation-bound first-pixel timestamp.',
                'No frame capture/profiler/forced GC runs inside timed samples.',
                'Generated nonsparse inputs and one protected MP3; no cloud or live library/device activity.'])
    if (report['source_sha256'] != report['source_sha256_after']
            or report['probe_sha256'] != report['probe_sha256_after']):
        raise RuntimeError('Production source or measurement probe changed during player probe')
    return report


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--corpus-dir', type=Path)
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--codecs', default='wav,mp3,aac,alac')
    parser.add_argument('--modes', default='BLUE,RGB,3BAND')
    parser.add_argument('--seconds', type=float, default=12)
    parser.add_argument('--runs', type=int, default=30)
    parser.add_argument('--unique-tracks', type=int, default=20)
    parser.add_argument('--timeout-ms', type=int, default=120000)
    parser.add_argument('--main-window', action='store_true')
    parser.add_argument('--autoplay', action='store_true', help='Muted real transport; includes preceding playing-track fade')
    parser.add_argument('--qt-paint', action='store_true', help='Separate Qt grab proxy after complete native readiness')
    parser.add_argument('--case-limit', type=int, default=0, help='Diagnostic only: stop after this many matrix samples')
    parser.add_argument('--child', choices=MODES, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.codecs = tuple(args.codecs.split(','))
    args.modes = tuple(args.modes.split(','))
    if (not args.codecs or set(args.codecs) - set(CODECS) or len(set(args.codecs)) != len(args.codecs)
            or not args.modes or set(args.modes) - set(MODES) or len(set(args.modes)) != len(args.modes)
            or not math.isfinite(args.seconds) or not 3 <= args.seconds <= 240
            or not 2 <= args.unique_tracks <= 64 or not 1 <= args.runs <= 1000 or args.timeout_ms < 1
            or args.case_limit < 0):
        parser.error('Unique supported codecs/modes, 3..240 seconds, 2..64 unique tracks and 1..1000 runs required')
    if args.prepare_only and args.corpus_dir is None:
        parser.error('--prepare-only requires --corpus-dir')
    return args


def main():
    args = arguments()
    if sys.platform != 'darwin':raise RuntimeError('Production player measurements require macOS/Cocoa')
    os.environ.setdefault('QT_QPA_PLATFORM', 'cocoa')
    args.out = args.out.resolve()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        if args.corpus_dir is None:
            args.corpus_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='soundbox-player-corpus-')))
        args.corpus_dir = args.corpus_dir.resolve()
        if args.child:
            corpus = validate_corpus(args.corpus_dir, json.loads((args.corpus_dir / 'corpus.json').read_text()))
            report = run_child(args, corpus)
        else:
            corpus = prepare_corpus(args.corpus_dir, args.codecs, args.seconds, args.unique_tracks)
            if args.prepare_only:
                report = dict(corpus=corpus, scope='corpus-generation-only-no-player-run')
            else:
                children = []
                for mode in args.modes:
                    output = args.out.with_name(args.out.stem + '-' + mode + '.json')
                    command = [sys.executable, str(Path(__file__).resolve()), '--child', mode,
                        '--out', str(output), '--corpus-dir', str(args.corpus_dir), '--runs', str(args.runs),
                        '--timeout-ms', str(args.timeout_ms), '--case-limit', str(args.case_limit)]
                    for name in ('main_window', 'autoplay', 'qt_paint'):
                        if getattr(args, name):command.append('--' + name.replace('_', '-'))
                    with output.with_suffix('.log').open('w') as log:
                        subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
                    children.append(json.loads(output.read_text()))
                report = dict(schema=1, scope='isolated-player-readiness', corpus=corpus, children=children)
        args.out.write_text(json.dumps(report, indent=2) + '\n')
    print('Report: ' + str(args.out), flush=True)


if __name__ == '__main__':
    main()

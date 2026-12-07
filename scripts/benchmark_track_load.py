"""Measure cached selected-track readiness through the production native player.

Uses only the hash-verified offline MP3/waveform fixture and a disposable cache.
No MainWindow, source discovery, AppData, accounts, devices or audible playback.
Readiness means cues, overview, detail and decoder are available; it is not an
onscreen presentation timestamp or a measurement of physical audio latency.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time


MODES = ('BLUE', 'RGB', '3BAND')
TIMINGS = ('request_return_ms', 'cues_grid_ms', 'complete_waveform_ms',
           'track_ready_ms', 'decoder_ready_ms', 'settled_ms', 'max_event_gap_ms')
CUES = ({'kind': 'hot', 'slot': 0, 'position_ms': 1000},
        {'kind': 'memory', 'slot': 0, 'position_ms': 2000})


def summarize(samples: list[float]) -> dict:
    """Keep every observation; nearest-rank p95 also works for small runs."""
    if not samples or any(not math.isfinite(value) or value < 0 for value in samples):
        raise ValueError('Expected finite, nonnegative timings')
    ordered = sorted(samples)
    return {'count': len(samples), 'median_ms': statistics.median(ordered),
            'p95_ms': ordered[math.ceil(len(ordered) * .95) - 1],
            'minimum_ms': ordered[0], 'maximum_ms': ordered[-1]}


def validate_sample(sample: dict) -> None:
    """A fast partial/failed surface must never enter a successful report."""
    for key in TIMINGS:
        value = sample.get(key)
        if (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError('Missing or invalid timing: ' + key)
    if not all(sample.get(key) is True for key in (
            'waveform_ready', 'workers_joined', 'cue_positions_match', 'paused')):
        raise ValueError('Selected-track readiness is incomplete')
    if sample.get('native_cue_count') != len(CUES):
        raise ValueError('Native cues are incomplete')
    if (sample.get('overview_count', 0) <= 0 or sample.get('detail_count', 0) <= 0
            or sample.get('audio_duration_ms', 0) <= 0 or sample.get('errors') != []):
        raise ValueError('Native surfaces or decoder are incomplete')
    if (sample['complete_waveform_ms'] > sample['track_ready_ms']
            or sample['settled_ms'] < max(sample['track_ready_ms'], sample['decoder_ready_ms'])):
        raise ValueError('Inconsistent readiness order')


def measure_load(player, track_id: str, source: Path, timeout_ms: int) -> dict:
    from PySide6.QtCore import QEventLoop, QTimer

    sample = {'errors': []}
    started = time.perf_counter()
    previous_tick = started
    largest_gap_ms = 0.0
    loop = QEventLoop()
    heartbeat = QTimer()
    heartbeat.setInterval(2)
    deadline = QTimer()
    deadline.setSingleShot(True)
    expired = False

    def elapsed():
        return (time.perf_counter() - started) * 1000

    def phase(name, _internal_ms):
        key = {'cues-grid-visible': 'cues_grid_ms',
               'complete-waveform-ready': 'complete_waveform_ms'}.get(name)
        if key is not None:
            sample.setdefault(key, elapsed())

    def ready():
        sample.setdefault('track_ready_ms', elapsed())

    def duration(milliseconds):
        if milliseconds > 0:
            sample.setdefault('decoder_ready_ms', elapsed())

    def failed(message):
        sample['errors'].append(message)
        loop.quit()

    def tick():
        nonlocal previous_tick, largest_gap_ms
        now = time.perf_counter()
        largest_gap_ms = max(largest_gap_ms, (now - previous_tick) * 1000)
        previous_tick = now
        if ('track_ready_ms' in sample and 'decoder_ready_ms' in sample
                and not player._waveform_tasks.pending):
            sample['settled_ms'] = elapsed()
            loop.quit()

    def timeout():
        nonlocal expired
        expired = True
        loop.quit()

    player.load_diagnostic.connect(phase)
    player.track_ready.connect(ready)
    player.player.durationChanged.connect(duration)
    player.playback_error.connect(failed)
    heartbeat.timeout.connect(tick)
    deadline.timeout.connect(timeout)
    try:
        heartbeat.start()
        deadline.start(timeout_ms)
        player.play_track(track_id, source, autoplay=False, cues=list(CUES), force_reload=True)
        sample['request_return_ms'] = elapsed()
        # A synchronous failure can arrive before entering the local loop.
        if not sample['errors']:
            loop.exec()
        if expired:
            raise RuntimeError('Selected-track load timed out')
        sample.update(
            max_event_gap_ms=largest_gap_ms,
            waveform_ready=player._waveform_ready,
            workers_joined=not bool(player._waveform_tasks.pending),
            cue_positions_match=(player.wave._cues == list(CUES)),
            native_cue_count=player.player.diagnostic_cue_marker_count(),
            overview_count=player.player.diagnostic_analysis_shape()[0],
            detail_count=player.player.diagnostic_detail_shape()[0],
            audio_duration_ms=player.player.duration(), paused=not player.is_playing())
        validate_sample(sample)
        return sample
    finally:
        heartbeat.stop()
        deadline.stop()
        player.load_diagnostic.disconnect(phase)
        player.track_ready.disconnect(ready)
        player.player.durationChanged.disconnect(duration)
        player.playback_error.disconnect(failed)


def benchmark(runs: int, modes: tuple[str, ...], timeout_ms: int) -> dict:
    from PySide6.QtCore import QStandardPaths, qVersion
    from PySide6.QtWidgets import QApplication
    from desktop.native_deck import native_library_path
    from desktop.player import PlayerBar
    from scripts.build_composition import source_fingerprint
    from scripts.check_fixtures import offline_path, waveform_reference
    from scripts.profile_player import offline_cache
    from soundbox.track_analysis import cache_path

    if runs < 1 or timeout_ms < 1 or not modes or any(mode not in MODES for mode in modes):
        raise ValueError('Positive runs/timeout and supported modes are required')
    if QApplication.instance() is not None:
        raise RuntimeError('Run the benchmark in its own process')
    QStandardPaths.setTestModeEnabled(True)
    app = QApplication(['soundbox-track-load-probe'])
    app.setOrganizationName('SoundboxDevelopment')
    app.setApplicationName('OfflineTrackLoadProbe')
    if app.platformName() != 'cocoa':
        raise RuntimeError('Native track-load measurements require the Cocoa platform')
    root, reference = waveform_reference()
    offline_path(root)
    native_library = native_library_path()
    if native_library is None:
        raise RuntimeError('Build the native deck before measuring track loads')
    player = None
    results = []
    with tempfile.TemporaryDirectory(prefix='soundbox-track-load-') as area:
        cache = Path(area)
        track_id, source = offline_cache(cache)
        target = cache_path(cache, track_id)
        before = hashlib.sha256(target.read_bytes()).hexdigest()
        try:
            for mode in modes:
                player = PlayerBar(waveform_mode=mode)
                player._deck_volume = 0.0
                player.audio.setVolume(0.0)
                if not player.player.is_native:
                    raise RuntimeError('Native player unavailable')
                player.track_analysis_dir = cache
                player.resize(1200, 190)
                player.show()
                app.processEvents()
                first = measure_load(player, track_id, source, timeout_ms)
                warm = [measure_load(player, track_id, source, timeout_ms) for _ in range(runs)]
                results.append({'mode': mode, 'first_load': first, 'warm_loads': warm,
                                'warm_summary': {key: summarize([row[key] for row in warm])
                                                 for key in TIMINGS}})
                player.shutdown()
                player.close()
                player.deleteLater()
                player = None
                app.processEvents()
            if hashlib.sha256(target.read_bytes()).hexdigest() != before:
                raise RuntimeError('Cached-load probe unexpectedly changed the waveform record')
            waveform_reference()  # protected source/cache/image bytes remain exact
        finally:
            if player is not None:
                player.shutdown()
                player.close()
            app.processEvents()
    return {'schema': 1, 'scope': 'source-native-player-cached-offline-mp3',
            'source_sha256': source_fingerprint(),
            'probe_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'native_library_sha256': hashlib.sha256(native_library.read_bytes()).hexdigest(),
            'python': platform.python_version(), 'qt': qVersion(), 'machine': platform.machine(),
            'fixture_source_sha256': reference['files'][reference['source_file']]['sha256'],
            'cached_record_unchanged': True, 'protected_fixture_unchanged': True,
            'audible_playback': False, 'modes': results,
            'limits': ['First load includes lazy player preparation, not a cold OS disk cache.',
                       'Readiness is not the physical first-pixel or first-audio timestamp.',
                       'Single local MP3 fixture; no cloud acquisition, uncached analysis, large-library '
                       'contention, other codecs, long sets or recipient hardware measured.']}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True, help='JSON report path')
    parser.add_argument('--runs', type=int, default=20, help='Warm loads per waveform mode')
    parser.add_argument('--mode', choices=(*MODES, 'all'), default='all')
    parser.add_argument('--timeout-ms', type=int, default=10000)
    args = parser.parse_args()
    if args.runs < 1 or args.timeout_ms < 1:
        parser.error('runs and timeout must be positive')
    if sys.platform != 'darwin':
        parser.error('Native track-load measurements require macOS')
    os.environ.setdefault('QT_QPA_PLATFORM', 'cocoa')
    modes = MODES if args.mode == 'all' else (args.mode,)
    report = benchmark(args.runs, modes, args.timeout_ms)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({row['mode']: row['warm_summary'] for row in report['modes']}, indent=2))


if __name__ == '__main__':
    main()

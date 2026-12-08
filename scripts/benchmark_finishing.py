"""Measure the finishing pass using disposable sources, state and device layouts.

Run this script in its own process on macOS/Cocoa. No live library, account,
Keychain, mounted device, audible playback or ordinary app input is involved.
Each component runs in a fresh child; all observations and first use are retained.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import cProfile
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import pstats
import struct
import subprocess
import sys
import tempfile
import time
from unittest import mock
import wave

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

COMPONENTS = ('startup', 'browser', 'player', 'planning')


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize(values: list[float]) -> dict:
    from scripts.benchmark_track_load import summarize as timings
    return timings(values)


def require_number(value) -> None:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('Expected a finite, nonnegative measurement')


def profile(operation) -> dict:
    """One separately reported diagnostic pass, never mixed into timing samples."""
    profiler = cProfile.Profile()
    started = time.perf_counter()
    cpu_started = time.process_time()
    profiler.runcall(operation)
    rows = []
    for (filename, line, name), (_, calls, own, cumulative, _) in pstats.Stats(profiler).stats.items():
        path = Path(filename)
        label = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name
        rows.append(dict(function=f'{label}:{line}:{name}', calls=calls,
                         own_ms=own * 1000, cumulative_ms=cumulative * 1000))
    return dict(elapsed_ms=(time.perf_counter() - started) * 1000,
                cpu_ms=(time.process_time() - cpu_started) * 1000,
                by_own_time=sorted(rows, key=lambda row: row['own_ms'], reverse=True)[:25],
                by_cumulative_time=sorted(rows, key=lambda row: row['cumulative_ms'], reverse=True)[:25])


def memory_bytes() -> int:
    # ru_maxrss is a lifetime maximum; use current resident memory for switching.
    return int(subprocess.check_output(
        ['/bin/ps', '-p', str(os.getpid()), '-o', 'rss='], text=True)) * 1024


def generated_wav(path: Path, seconds: float, *, sparse: bool = False,
                  sample_rate: int = 22050, amplitude: int = 4000, channels: int = 1) -> dict:
    """Bounded generated PCM; sparse silence is only for cached long-timeline loads."""
    if seconds <= 0 or sample_rate < 8000 or not 0 <= amplitude < 32768 or channels not in (1, 2):
        raise ValueError('Positive duration, supported rate and bounded amplitude required')
    frames = round(seconds * sample_rate)
    data_size = frames * 2 * channels
    if not 0 < data_size < 2**32 - 36:
        raise ValueError('Generated PCM exceeds RIFF bounds')
    path.parent.mkdir(parents=True, exist_ok=True)
    if sparse:
        header = struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', data_size + 36,
                             b'WAVE', b'fmt ', 16, 1, channels, sample_rate,
                             sample_rate * 2 * channels, 2 * channels, 16, b'data', data_size)
        with path.open('xb') as stream:
            stream.write(header)
            stream.seek(data_size - 1, 1)
            stream.write(b'\0')
    else:
        import numpy as np
        with wave.open(str(path), 'wb') as stream:
            stream.setnchannels(channels)
            stream.setsampwidth(2)
            stream.setframerate(sample_rate)
            for start in range(0, frames, sample_rate):
                sample = np.arange(start, min(start + sample_rate, frames), dtype=np.float64)
                # Deterministic tonal signal plus a 120-BPM transient envelope.
                envelope = .35 + .65 * np.exp(-(sample % (sample_rate // 2)) / (sample_rate / 30))
                values = (amplitude * np.sin(sample * (2 * math.pi * 174 / sample_rate)) * envelope)
                stream.writeframesraw(np.repeat(np.rint(values).astype('<i2'), channels).tobytes())
    observation = path.stat()
    with wave.open(str(path), 'rb') as stream:
        if (stream.getnframes(), stream.getframerate(), stream.getnchannels()) != (frames, sample_rate, channels):
            raise RuntimeError('Generated audio timeline is incomplete')
    return dict(frames=frames, sample_rate=sample_rate, channels=channels, duration_ms=round(frames / sample_rate * 1000),
                logical_bytes=observation.st_size, allocated_bytes=observation.st_blocks * 512,
                sparse=sparse)


def file_witness(root: Path) -> dict[str, str]:
    return {str(path.relative_to(root)): digest(path)
            for path in sorted(root.rglob('*')) if path.is_file()}


@contextmanager
def qt_environment(area: Path):
    """Private Qt roots precede app creation; public providers deny personal services."""
    from PySide6.QtCore import QStandardPaths
    from PySide6.QtWidgets import QApplication

    if QApplication.instance() is not None:
        raise RuntimeError('A finishing component requires its own QApplication process')
    QStandardPaths.setTestModeEnabled(True)
    original = QStandardPaths.writableLocation
    private = {kind: str(area / name) for kind, name in (
        (QStandardPaths.AppDataLocation, 'data'),
        (QStandardPaths.AppLocalDataLocation, 'data'),
        (QStandardPaths.CacheLocation, 'cache'),
        (QStandardPaths.AppConfigLocation, 'config'))}
    with mock.patch.object(QStandardPaths, 'writableLocation',
                           side_effect=lambda kind: private.get(kind) or original(kind)):
        app = QApplication(['soundbox-finishing-probe'])
        app.setOrganizationName('SoundboxDevelopment')
        app.setApplicationName('FinishingProbe')
        if app.platformName() != 'cocoa':
            raise RuntimeError('Finishing GUI measurements require Cocoa')
        yield app
        app.processEvents()


def gui_sample(app, operation, *, paint=None) -> dict:
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest

    previous_tick = time.perf_counter()
    largest_gap_ms = 0.0
    timer = QTimer()
    timer.setInterval(2)

    def heartbeat():
        nonlocal previous_tick, largest_gap_ms
        now = time.perf_counter()
        largest_gap_ms = max(largest_gap_ms, (now - previous_tick) * 1000)
        previous_tick = now

    timer.timeout.connect(heartbeat)
    timer.start()
    QTest.qWait(4)
    previous_tick = time.perf_counter()
    largest_gap_ms = 0.0
    started = time.perf_counter()
    cpu_started = time.process_time()
    try:
        operation()
        returned = (time.perf_counter() - started) * 1000
        app.processEvents()
        if paint is not None and paint().isNull():
            raise RuntimeError('Complete browser paint proxy is unavailable')
        elapsed = (time.perf_counter() - started) * 1000
        cpu = (time.process_time() - cpu_started) * 1000
        QTest.qWait(4)
        return dict(request_return_ms=returned, elapsed_ms=elapsed,
                    cpu_ms=cpu, max_event_gap_ms=largest_gap_ms)
    finally:
        timer.stop()


def startup_component(args, area: Path) -> dict:
    from scripts.benchmark_startup import prepare, validate_result

    state = area / 'state'
    state.mkdir()
    prepare(state, None, args.tracks)
    samples = []
    command = ([str(args.app.resolve() / 'Contents/MacOS/Soundbox')]
               if args.app else [sys.executable, str(ROOT / 'soundbox_app.py')])
    for index in range(args.runs + 1):
        report = area / f'launch-{index}.json'
        env = dict(os.environ, QT_QPA_PLATFORM='cocoa',
                   SOUNDBOX_BENCHMARK_LAUNCH_NS=str(time.monotonic_ns()))
        run = subprocess.run([*command, '--benchmark-startup', str(state), str(report)],
                             cwd=ROOT, env=env, capture_output=True, text=True, timeout=90)
        if run.returncode:
            raise RuntimeError('Isolated startup failed: ' + run.stdout[-2000:] + run.stderr[-4000:])
        sample = json.loads(report.read_text())
        validate_result(sample, require_desktop_ready=True)
        if not sample.get('splash_closed'):
            raise RuntimeError('Startup exposed the desktop before splash handoff')
        samples.append(sample)
    identity = dict(kind='source', command='soundbox_app.py --benchmark-startup')
    if args.app:
        import plistlib
        identity = plistlib.loads((args.app / 'Contents/Info.plist').read_bytes())
        identity = {key: identity.get(key) for key in (
            'CFBundleVersion', 'SoundboxSourceRevision', 'SoundboxSourceFingerprint', 'SoundboxBuildProfile')}
        identity.update(kind='packaged', executable_sha256=digest(args.app / 'Contents/MacOS/Soundbox'))
    return dict(scope='complete-synthetic-snapshot-startup', tracks=args.tracks, artifact=identity,
                first_load=samples[0], warm_loads=samples[1:],
                warm_summary={key: summarize([row[key] for row in samples[1:]])
                              for key in ('elapsed_ms', 'max_event_gap_ms')},
                peak_rss_summary_bytes={key.replace('_ms', '_bytes'): value for key, value in
                    summarize([row['peak_rss_bytes'] for row in samples[1:]]).items()},
                limits=['Synthetic prepared metadata; no live source query, account or device.',
                        'Paint proxy and readiness handoff, not physical first-pixel latency.',
                        'First use does not flush operating-system caches.'])


def browser_component(args, area: Path) -> dict:
    from soundbox.library import Library, Track
    from soundbox.providers import Providers
    from PySide6.QtCore import QCoreApplication, QEvent
    from desktop.app import MainWindow
    from desktop.trees import ARTIST_TRACK_ROLE

    tracks = {str(index): Track(str(index), f'Probe track {index:06d}', f'Group{index % 300:03d}',
                (area / 'missing' / f'{index}.wav').as_uri(), bpm='140',
                genre='BenchmarkNeedle' if index % 97 == 0 else 'Other', added_ts=index + 1)
              for index in range(args.tracks)}
    library = Library(tracks, [], area / 'source-disabled.db', source_kind='cache')
    expected = {'benchmarkneedle': {key for key in tracks if int(key) % 97 == 0},
                'group017': {key for key in tracks if int(key) % 300 == 17},
                'absent-probe': set(), '': set(tracks)}
    with qt_environment(area) as app, ExitStack() as guards:
        guards.enter_context(mock.patch.object(MainWindow, '_refresh_devices'))
        guards.enter_context(mock.patch('soundbox.rekordbox_db.load_live',
                                       side_effect=AssertionError('Live sources are forbidden in the probe')))
        started = time.perf_counter()
        window = MainWindow(providers=Providers('public'), isolated_dir=area / 'data')
        construction_ms = (time.perf_counter() - started) * 1000
        try:
            def apply():
                window.lib = library
                window._apply_loaded_library()
                window._show_collection()
            projection = gui_sample(app, apply, paint=window.grab)
            if len(window._artists_rows) != args.tracks or window.model.rowCount() != args.tracks:
                raise RuntimeError('Library projection is incomplete')
            window.resize(1200, 800)
            window.show()
            app.processEvents()
            window.table.setCurrentIndex(window.model.index(0, 0))
            searches = []
            for iteration in range(args.runs):
                for query, identities in expected.items():
                    sample = gui_sample(app, lambda query=query: window.search.setText(query), paint=window.grab)
                    actual = {row['id'] for row in window.model._rows}
                    visible_artists = {window.artists_view.topLevelItem(i).child(j).data(0, ARTIST_TRACK_ROLE)
                        for i in range(window.artists_view.topLevelItemCount())
                        for j in range(window.artists_view.topLevelItem(i).childCount())
                        if not window.artists_view.topLevelItem(i).isHidden()
                        and not window.artists_view.topLevelItem(i).child(j).isHidden()}
                    if actual != identities or visible_artists != identities:
                        raise RuntimeError('Search returned an incomplete or mismatched browser surface')
                    searches.append(dict(iteration=iteration, query=query, matched=len(actual), **sample))
            navigation = []
            for _ in range(args.runs):
                navigation.append(gui_sample(app, window._show_artists, paint=window.grab))
                navigation.append(gui_sample(app, window._show_collection, paint=window.grab))
            search_profile = profile(lambda: (window.search.setText('benchmarkneedle'), window.search.setText('')))
            return dict(scope='synthetic-complete-window-browser', tracks=args.tracks,
                        construction_ms=construction_ms, complete_projection=projection,
                        searches=searches, navigation=navigation,
                        search_summary={query: {key: summarize([row[key] for row in searches if row['query'] == query])
                                                 for key in ('elapsed_ms', 'request_return_ms', 'max_event_gap_ms')}
                                        for query in expected},
                        navigation_summary={key: summarize([row[key] for row in navigation])
                                            for key in ('elapsed_ms', 'max_event_gap_ms')},
                        search_profile=search_profile, complete_surface=True,
                        limits=['Generated metadata and missing disposable media paths.',
                                'Includes synchronous paint proxy; excludes compositor first-pixel timing.',
                                'No mounted devices, source writers, credentials or personal services.'])
        finally:
            window.shutdown()
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()


def prepare_long_cache(cache: Path, source: Path, seconds: float) -> dict:
    import numpy as np
    from soundbox.track_analysis import store, verify_complete
    from soundbox.waveform_detail import DETAIL_MODEL, IMPORTED_COLOR_MODEL

    detail_count = round(seconds * 1000)
    color_count = round(seconds * 150)
    random = np.random.default_rng(193)
    # Nonconstant signed contours exercise actual section decompression and
    # native buffer sizes instead of timing a tiny compressed constant record.
    minimum = (-random.integers(1024, 16384, size=detail_count, dtype=np.int16)).astype('<i2').tobytes()
    maximum = random.integers(1024, 24000, size=detail_count, dtype=np.int16).astype('<i2').tobytes()
    data = dict(detail_minimum_values=minimum, detail_maximum_values=maximum,
                detail_rate=1000.0, overview_heights=b'\x90' * color_count,
                overview_rgb=b'\x40\x90\x50' * color_count,
                blue_detail=b'\x7f' * color_count, rgb_detail=b'\xe4\x7c' * color_count,
                three_band=b'\x30\x40\x50' * color_count,
                sample_rate=150.0, color_model=IMPORTED_COLOR_MODEL, waveform_model=DETAIL_MODEL,
                timeline_sample_rate=8000, beats=[[1, 0, 120.0], [2, 500, 120.0]])
    path = store(cache, 'long', source, data)
    if path is None or not verify_complete(cache, 'long', source):
        raise RuntimeError('Generated long-timeline record is incomplete')
    return dict(duration_ms=round(seconds * 1000), detail_count=detail_count,
                color_count=color_count, cache_bytes=path.stat().st_size,
                cache_sha256=digest(path))


def player_component(args, area: Path) -> dict:
    from PySide6.QtCore import QCoreApplication, QEvent
    from desktop.player import PlayerBar
    from scripts.benchmark_track_load import measure_load
    from scripts.profile_player import offline_cache
    from scripts.check_fixtures import waveform_reference
    from soundbox import track_analysis

    source = area / 'generated.wav'
    short = generated_wav(source, args.uncached_seconds)
    long_source = area / 'long.wav'
    long_audio = generated_wav(long_source, args.long_minutes * 60, sparse=True, sample_rate=8000)
    audio_before = {name: digest(path) for name, path in (('short', source), ('long', long_source))}
    cache = area / 'analysis'
    long_cache = prepare_long_cache(cache, long_source, args.long_minutes * 60)
    long_before = digest(track_analysis.cache_path(cache, 'long'))
    fixture_track, fixture_source = offline_cache(cache)
    fixture_before = digest(track_analysis.cache_path(cache, fixture_track))
    modes = []
    with qt_environment(area) as app:
        player = PlayerBar()
        player._deck_volume = 0.0
        player.audio.setVolume(0.0)
        player.track_analysis_dir = cache
        player.resize(1200, 190)
        player.show()
        app.processEvents()
        if not player.player.is_native:
            raise RuntimeError('Native player is unavailable')
        try:
            for mode in ('BLUE', 'RGB', '3BAND'):
                player.set_waveform_mode(mode)
                identity = 'generated-' + mode
                first = measure_load(player, identity, source, args.timeout_ms)
                warm = [measure_load(player, identity, source, args.timeout_ms) for _ in range(args.runs)]
                pinned = [measure_load(player, fixture_track, fixture_source, args.timeout_ms) for _ in range(args.runs)]
                long_samples = [measure_load(player, 'long', long_source, args.timeout_ms) for _ in range(args.runs)]
                if any(abs(row['audio_duration_ms'] - long_audio['duration_ms']) > 1 for row in long_samples):
                    raise RuntimeError('Long audio and native timeline durations disagree')
                modes.append(dict(mode=mode, uncached_generated=first, cached_generated=warm,
                                  pinned_cached=pinned, long_cached=long_samples,
                                  summary={label: {key: summarize([row[key] for row in samples])
                                                  for key in ('complete_waveform_ms', 'settled_ms', 'max_event_gap_ms')}
                                           for label, samples in (('cached_generated', warm),
                                                ('pinned_cached', pinned), ('long_cached', long_samples))}))
            memory = [dict(index=0, phase='before-switching', rss_bytes=memory_bytes())]
            for index in range(args.switches):
                identity, audio = ('long', long_source) if index % 2 else (fixture_track, fixture_source)
                sample = measure_load(player, identity, audio, args.timeout_ms)
                gc.collect()
                app.processEvents()
                memory.append(dict(index=index + 1, phase='long' if index % 2 else 'short',
                                   rss_bytes=memory_bytes(), settled_ms=sample['settled_ms'],
                                   workers_joined=sample['workers_joined']))
            analysis_profile = profile(lambda: track_analysis.analyze_soundfile(source))
        finally:
            player.shutdown()
            player.close()
            player.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()
        memory.append(dict(index=args.switches + 1, phase='after-player-shutdown', rss_bytes=memory_bytes()))
    if digest(track_analysis.cache_path(cache, 'long')) != long_before:
        raise RuntimeError('Long cached load rewrote its prepared record')
    if digest(track_analysis.cache_path(cache, fixture_track)) != fixture_before:
        raise RuntimeError('Pinned cached load rewrote its prepared record')
    if audio_before != {name: digest(path) for name, path in (('short', source), ('long', long_source))}:
        raise RuntimeError('Selected loads changed generated source audio')
    waveform_reference()
    return dict(scope='generated-and-pinned-native-selected-player', generated_audio=short,
                long_audio=long_audio, long_cache=long_cache, modes=modes,
                switching_memory=memory, analysis_profile=analysis_profile,
                source_inputs_unchanged=True, cached_records_unchanged=True,
                audible_playback=False,
                limits=['Generated long audio is sparse silence with a synthetic complete imported-style waveform.',
                        'It measures long-timeline cache/native upload and decoder opening, not two-hour fresh analysis.',
                        'Current RSS includes allocator retention; these observations alone do not establish a leak.',
                        'No cloud acquisition, physical audio latency or live-library contention.'])


def planning_fixture(area: Path, count: int):
    from clickwheel.ipod.ipod_models import capabilities_for_family_gen
    from clickwheel.ipod.itunesdb_writer import ChecksumType, write_itunesdb
    from soundbox.library import Library, Playlist, Track

    sources = area / 'sources'
    tracks = {}
    for index in range(count):
        path = sources / f'{index}.wav'
        generated_wav(path, .1, sample_rate=44100, amplitude=1000 + index % 10000, channels=2)
        tracks[str(index)] = Track(str(index), f'Export {index}', 'Generated artist', path.as_uri(),
                                   bpm='140', added_ts=index + 1)
    playlists = [Playlist(f'Plan {index}', [], list(tracks)[index::10] + [str(index % count)], pid=str(index))
                 for index in range(min(10, count))]
    library = Library(tracks, playlists, sources)
    targets = {}
    for role in ('stock', 'dual'):
        target = area / role
        (target / 'iPod_Control/iTunes').mkdir(parents=True)
        if role == 'dual':
            (target / '.rockbox').mkdir()
        if not write_itunesdb(target, [], backup=False, force_checksum=ChecksumType.NONE,
                              capabilities=capabilities_for_family_gen('iPod Video', '5.5th Gen')):
            raise RuntimeError('Generated stock catalog could not be rendered')
        targets[role] = target
    return library, playlists, targets


def planning_component(args, area: Path) -> dict:
    from soundbox import stock_ipod, dual_ipod, cdj_catalog
    from soundbox.rockbox_media import RockboxArtworkCache, RockboxMediaCache
    from soundbox.stock_artwork import StockArtworkCache
    from scripts.benchmark_cdj_catalog import fixture as cdj_fixture

    library, playlists, targets = planning_fixture(area, args.planning_tracks)
    before = {role: file_witness(target) for role, target in targets.items()}
    source_before = file_witness(area / 'sources')
    memberships = [list(playlist.keys) for playlist in playlists]
    media_cache = RockboxMediaCache(area / 'media-cache')
    artwork_cache = RockboxArtworkCache(area / 'rockbox-art')
    stock_artwork = StockArtworkCache(area / 'stock-art')

    def stock():
        return stock_ipod.plan_stock_ipod_sync(library, playlists, targets['stock'],
            model_number='MA446', filesystem='msdos', usb_family='iPod Video')

    def dual():
        return dual_ipod.plan_dual_ipod_sync(library, playlists, targets['dual'],
            model_number='MA446', filesystem='msdos', usb_family='iPod Video',
            rockbox_media_cache=media_cache, rockbox_art_cache=artwork_cache,
            stock_art_cache=stock_artwork)

    reports = {}
    for role, operation in (('stock', stock), ('dual', dual)):
        samples = []
        for _ in range(args.runs + 1):
            started = time.perf_counter()
            cpu_started = time.process_time()
            plan = operation()
            elapsed = (time.perf_counter() - started) * 1000
            cpu = (time.process_time() - cpu_started) * 1000
            stock_plan = plan.stock if role == 'dual' else plan
            if (stock_plan.final_track_count != args.planning_tracks or stock_plan.omissions
                    or stock_plan.source_track_count != sum(len(playlist.keys) for playlist in playlists)
                    or len(stock_plan.source_device_paths) != args.planning_tracks):
                raise RuntimeError('Offline export plan omitted a generated selected track')
            if role == 'dual' and (plan.missing or plan.unsupported or len(plan.playlists) != len(playlists)):
                raise RuntimeError('Offline dual plan is incomplete')
            samples.append(dict(elapsed_ms=elapsed, cpu_ms=cpu,
                                final_tracks=stock_plan.final_track_count,
                                playlist_count=len(stock_plan.playlist_names),
                                source_bindings=len(stock_plan.source_device_paths)))
        reports[role] = dict(first_plan=samples[0], warm_plans=samples[1:],
                             warm_summary={key: summarize([row[key] for row in samples[1:]])
                                           for key in ('elapsed_ms', 'cpu_ms')},
                             cpu_profile=profile(operation))
    native, previous = cdj_fixture(args.planning_tracks, min(200, args.planning_tracks))
    previous_before = json.dumps(previous, sort_keys=True)
    catalog_before = json.dumps(native.catalog, sort_keys=True)
    cdj_samples = []
    for _ in range(args.runs + 1):
        started = time.perf_counter()
        result = cdj_catalog.current_baseline(native, previous, 42)
        elapsed = (time.perf_counter() - started) * 1000
        if len(result['view']['track_rows']) != args.planning_tracks or '1' in result['track_inputs']:
            raise RuntimeError('CDJ reconciliation lost rows or retained changed input proof')
        cdj_samples.append(elapsed)
    reports['cdj_reconciliation'] = dict(first_ms=cdj_samples[0], warm_ms=cdj_samples[1:],
        warm_summary=summarize(cdj_samples[1:]),
        cpu_profile=profile(lambda: cdj_catalog.current_baseline(native, previous, 42)))
    if (source_before != file_witness(area / 'sources')
            or any(before[role] != file_witness(target) for role, target in targets.items())
            or memberships != [list(playlist.keys) for playlist in playlists]
            or previous_before != json.dumps(previous, sort_keys=True)
            or catalog_before != json.dumps(native.catalog, sort_keys=True)):
        raise RuntimeError('Offline planning mutated captured sources, targets or selections')
    return dict(scope='generated-offline-stock-dual-and-cdj-planning', tracks=args.planning_tracks,
                playlists=len(playlists), target_files_unchanged=True, source_files_unchanged=True,
                selection_unchanged=True, reports=reports,
                limits=['Generated empty stock/dual catalogs and short distinct WAVs; no physical USB writes.',
                        'Plans retain normal source verification/rendering; no commit/publication is invoked.',
                        'Synthetic target uses the host filesystem with explicit modeled FAT32 capability.',
                        'CDJ component measures Python catalog reconciliation, not full export throughput.'])


def validate_report(report: dict) -> None:
    from scripts.benchmark_track_load import validate_sample
    from scripts.benchmark_startup import validate_result

    if report.get('schema') != 1 or report.get('component') not in COMPONENTS:
        raise ValueError('Unknown finishing report')
    if not report.get('source_sha256') or report.get('source_sha256') != report.get('source_sha256_after'):
        raise ValueError('Production source changed during a benchmark component')
    result = report.get('result', {})
    component = report['component']
    if not result.get('scope'):
        raise ValueError('Missing component result')
    if component == 'startup':
        samples = [result.get('first_load', {}), *result.get('warm_loads', [])]
        if len(samples) < 2:
            raise ValueError('Missing first-use or repeat startup samples')
        for sample in samples:
            validate_result(sample, require_desktop_ready=True)
            if sample.get('splash_closed') is not True:
                raise ValueError('Startup splash handoff is incomplete')
            for key in ('elapsed_ms', 'max_event_gap_ms', 'peak_rss_bytes'):
                require_number(sample.get(key))
    elif component == 'browser':
        if result.get('complete_surface') is not True or not result.get('tracks'):
            raise ValueError('Partial browser result')
        if {row.get('query') for row in result.get('searches', [])} != {
                'benchmarkneedle', 'group017', 'absent-probe', ''} or not result.get('navigation'):
            raise ValueError('Missing search or navigation samples')
        for sample in [result.get('complete_projection', {}), *result['searches'], *result['navigation']]:
            for key in ('elapsed_ms', 'request_return_ms', 'max_event_gap_ms'):
                require_number(sample.get(key))
    elif component == 'player':
        if not all(result.get(key) is True for key in ('source_inputs_unchanged', 'cached_records_unchanged')):
            raise ValueError('Player inputs changed')
        if {row.get('mode') for row in result.get('modes', [])} != {'BLUE', 'RGB', '3BAND'}:
            raise ValueError('Missing waveform modes')
        for mode in result['modes']:
            for key in ('cached_generated', 'pinned_cached', 'long_cached'):
                if not mode.get(key):
                    raise ValueError('Missing player timing samples')
            for sample in [mode.get('uncached_generated', {}), *mode['cached_generated'],
                           *mode['pinned_cached'], *mode['long_cached']]:
                validate_sample(sample)
        if not result.get('switching_memory'):
            raise ValueError('Missing switching memory samples')
        for sample in result['switching_memory']:
            if sample.get('rss_bytes', 0) <= 0 or sample.get('workers_joined', True) is not True:
                raise ValueError('Invalid memory or unjoined switching worker')
    elif component == 'planning':
        if not all(result.get(key) is True for key in (
                'target_files_unchanged', 'source_files_unchanged', 'selection_unchanged')):
            raise ValueError('Planning inputs changed')
        if set(result.get('reports', {})) != {'stock', 'dual', 'cdj_reconciliation'}:
            raise ValueError('Missing export planning reports')
        for role in ('stock', 'dual'):
            plan = result['reports'][role]
            if not plan.get('warm_plans'):
                raise ValueError('Missing repeated export planning samples')
            for sample in [plan.get('first_plan', {}), *plan['warm_plans']]:
                for key in ('elapsed_ms', 'cpu_ms'):
                    require_number(sample.get(key))
                if sample.get('final_tracks') != result.get('tracks'):
                    raise ValueError('Incomplete export track plan')
        catalog = result['reports']['cdj_reconciliation']
        if not catalog.get('warm_ms'):
            raise ValueError('Missing CDJ reconciliation samples')
        for sample in [catalog.get('first_ms'), *catalog['warm_ms']]:
            require_number(sample)


def run_component(args) -> dict:
    from scripts.build_composition import source_fingerprint
    from desktop.native_deck import native_library_path

    before = source_fingerprint()
    native = native_library_path()
    with tempfile.TemporaryDirectory(prefix='soundbox-finishing-') as directory:
        result = globals()[args.child + '_component'](args, Path(directory))
    report = dict(schema=1, component=args.child, source_sha256=before,
                  source_sha256_after=source_fingerprint(), probe_sha256=digest(Path(__file__)),
                  native_library_sha256=digest(native) if native else None,
                  python=platform.python_version(), machine=platform.machine(), result=result)
    validate_report(report)
    return report


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--app', type=Path, help='Optional packaged app for isolated startup; source is default')
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--tracks', type=int, default=10000)
    parser.add_argument('--planning-tracks', type=int, default=250)
    parser.add_argument('--long-minutes', type=float, default=120)
    parser.add_argument('--uncached-seconds', type=float, default=12)
    parser.add_argument('--switches', type=int, default=40)
    parser.add_argument('--timeout-ms', type=int, default=60000)
    parser.add_argument('--component', choices=(*COMPONENTS, 'all'), default='all')
    parser.add_argument('--child', choices=COMPONENTS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if (min(args.runs, args.tracks, args.planning_tracks, args.switches, args.timeout_ms) < 1
            or not 3 <= args.uncached_seconds <= 300 or not 1 <= args.long_minutes <= 180
            or args.tracks > 50000 or args.planning_tracks > 2000):
        parser.error('Positive bounded counts, 3..300 uncached seconds and 1..180 long minutes required')
    return args


def main():
    args = arguments()
    if sys.platform != 'darwin':
        raise RuntimeError('Finishing measurements require the supported macOS platform')
    os.environ.setdefault('QT_QPA_PLATFORM', 'cocoa')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.child:
        result = run_component(args)
    else:
        from scripts.build_composition import source_fingerprint
        source_before = source_fingerprint()
        components = COMPONENTS if args.component == 'all' else (args.component,)
        reports = {}
        parts = args.out.parent / (args.out.stem + '-parts')
        parts.mkdir(exist_ok=True)
        for component in components:
            output = parts / f'{component}.json'
            command = [sys.executable, str(Path(__file__).resolve()), '--child', component,
                       '--out', str(output.resolve()), '--runs', str(args.runs), '--tracks', str(args.tracks),
                       '--planning-tracks', str(args.planning_tracks), '--long-minutes', str(args.long_minutes),
                       '--uncached-seconds', str(args.uncached_seconds), '--switches', str(args.switches),
                       '--timeout-ms', str(args.timeout_ms)]
            if args.app:
                command.extend(('--app', str(args.app.resolve())))
            with (parts / f'{component}.log').open('w') as log:
                run = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=1800)
            if run.returncode:
                raise RuntimeError(f'{component} failed; inspect {parts / (component + ".log")}')
            reports[component] = json.loads(output.read_text())
            validate_report(reports[component])
            print(f'{component}: complete', flush=True)
        if source_fingerprint() != source_before or any(row['source_sha256'] != source_before for row in reports.values()):
            raise RuntimeError('Production source changed across the finishing run')
        result = dict(schema=1, scope='isolated-finishing-pass', source_sha256=source_before,
                      probe_sha256=digest(Path(__file__)), components=reports,
                      limits=['Single host and generated/pinned offline inputs; not recipient qualification.',
                              'All timings retain observations and expose endpoints; no slow samples are discarded.'])
    args.out.write_text(json.dumps(result, indent=2) + '\n')
    print('Report: ' + str(args.out), flush=True)


if __name__ == '__main__':
    main()

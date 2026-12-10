"""Measure isolated desktop interactions over generated 10k/100k libraries.

Each size runs in its own Cocoa process with private state, public providers and
disabled source/device discovery. Samples time dispatch, asynchronous completion
and a complete Qt paint proxy separately; they do not measure physical pixels or
audio. No real application receives input and no device/source writer is used.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Callable
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

METRICS = ('request_return_ms', 'complete_paint_proxy_ms', 'max_event_gap_ms', 'cpu_ms')
TARGETS = dict(handler_p95_ms=8.0, prepared_paint_p95_ms=50.0,
               search_p95_ms=100.0, max_event_gap_ms=50.0)
UNMEASURED = {
    'startup_readiness': 'Use benchmark_startup.py for splash and complete packaged/source launch readiness.',
    'audible_playback': 'Use benchmark_track_load.py; no physical audio timing is claimed.',
    'cue_grid_metadata_writes': 'Use benchmark_edit_pipeline.py for generated admission/readback/ACK pressure.',
    'long_grid_editing': 'Use benchmark_edit_pipeline.py --grid-rows 20000; no loaded timeline in this probe.',
    'physical_device_operations': 'Generated device presentation only; no mount, export, deletion or eject.',
    'connected_services': 'Public providers deny account, credential and network services.',
    'deliberate_load_order_capture': 'Loaded navigation uses one pinned current occurrence; full supplying-order capture is not timed.',
}


def distribution(values):
    if not values or any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
                         for value in values):
        raise ValueError('Expected finite nonnegative observations')
    ordered = sorted(values)
    return dict(count=len(values), median_ms=statistics.median(ordered),
                p95_ms=ordered[math.ceil(len(ordered) * .95) - 1],
                p99_ms=ordered[math.ceil(len(ordered) * .99) - 1],
                minimum_ms=ordered[0], maximum_ms=ordered[-1])


def generated_library(area: Path, count: int):
    """Native membership and display facts only; the source sentinel is not SQL."""
    from soundbox.library import Library, Playlist, Track

    if type(count) is not int or not 4 <= count <= 100_000:
        raise ValueError('Generated library size must be4..100000')
    source = area / 'source-disabled.db'
    source.write_bytes(b'Generated identity sentinel; never SQL')
    tracks = {}
    for index in range(count):
        identity = str(index + 1)
        tracks[identity] = Track(identity, f'Probe track {index:06d}', f'Group{index % 300:03d}',
            (area / 'missing' / f'{index}.wav').as_uri(), bpm='140', key='8A',
            genre='BenchmarkNeedle' if index % 97 == 0 else 'Other', total_time=180 + index % 120,
            added_ts=index + 1, source_uuid=f'00000000-0000-4000-8000-{index + 1:012d}',
            source_tag_ids=[])
    keys = list(tracks)
    # Full-size list plus duplicate occurrences. A second list is exactly100k
    # at maximum size and permits a separate full-size authored-order check.
    repeated = [*keys, keys[0], keys[-1], keys[0]]
    playlists = [Playlist('All Local', [], repeated, 'ordinary'),
                 Playlist('Full Library', [], keys, 'full'),
                 Playlist('Recent Smart', [], keys[::2], 'smart')]
    nodes = [dict(ID=row.pid, UUID='playlist-' + row.pid, Name=row.name,
                  ParentID='root', Seq=index + 1, Attribute=4 if row.pid == 'smart' else 0,
                  SmartList='<generated/>' if row.pid == 'smart' else '', rb_local_deleted=0)
             for index, row in enumerate(playlists)]
    members = [dict(ID=f'{row.pid}-{index}', UUID=f'member-{row.pid}-{index}', PlaylistID=row.pid,
                    ContentID=identity, TrackNo=index + 1, rb_local_deleted=0)
               for row in playlists if row.pid != 'smart'
               for index, identity in enumerate(row.keys)]
    library = Library(tracks, playlists, source, source_kind='rekordbox-db',
        source_library_id='generated-responsiveness',
        source_playlist_catalog=dict(nodes=nodes, members=members, revision='a' * 64))
    return library, dict(Local=repeated)


def rss_bytes(pid=None):
    """Current RSS for an exact owned PID, never process arguments or peak RSS."""
    return int(subprocess.check_output(['/bin/ps', '-p', str(os.getpid() if pid is None else pid), '-o', 'rss='],
                                       text=True)) * 1024


def memory_sample(window, iteration):
    """Account for the desktop and its resident query/cache/native-reader actors."""
    main = rss_bytes()
    helpers = {}
    services = (('browser_query', getattr(getattr(window, '_browser_queries', None), 'service', None)),
                ('cache', getattr(window, '_cache_process', None)),
                ('native_reader', getattr(window, 'native_reader', None)))
    seen = {os.getpid()}
    for label, service in services:
        process = getattr(service, 'process', None)
        if process is None:
            process = getattr(getattr(service, 'worker', None), 'process', None)
        if process is None:
            continue
        pid = process.pid
        if pid in seen:
            raise RuntimeError('Owned helper memory aliases an already counted process')
        seen.add(pid)
        running = process.poll() is None
        resident = 0
        if running:
            try:
                resident = rss_bytes(pid)
            except (subprocess.CalledProcessError, ValueError):
                if process.poll() is None:
                    raise
                running = False
        helpers[label] = dict(pid=pid, running=running, rss_bytes=resident)
    return dict(iteration=iteration, pid=os.getpid(), rss_bytes=main, helpers=helpers,
                aggregate_rss_bytes=main + sum(value['rss_bytes'] for value in helpers.values()))


@dataclass
class Interaction:
    name: str
    dispatch: Callable
    prepare: Callable = lambda: None
    ready: Callable = lambda: True
    verify: Callable = lambda: True
    finish: Callable = lambda: None
    kind: str = 'prepared'


def await_ready(predicate, *, timeout_ms, label):
    from PySide6.QtCore import QEventLoop, QTimer

    if predicate():
        return
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(2)
    deadline = QTimer()
    deadline.setSingleShot(True)
    errors = []

    def check():
        try:
            if predicate():
                loop.quit()
        except Exception as error:
            errors.append(error)
            loop.quit()

    poll.timeout.connect(check)
    deadline.timeout.connect(loop.quit)
    poll.start()
    deadline.start(timeout_ms)
    try:
        loop.exec()
    finally:
        poll.stop()
        deadline.stop()
    if errors:
        raise errors[0]
    if not predicate():
        raise RuntimeError(f'{label}: complete result did not arrive')


def browser_ready(window):
    """Generation-bound query work is part of complete presentation readiness."""
    from desktop.browser_preparation import presentation_ready
    return presentation_ready(window)


def visible_artist_ids(window):
    """Read presented model rows without materializing virtual item handles."""
    model = getattr(window._artists_browser, 'model', None)
    if model is not None and hasattr(model, '_visible'):
        return {row['id'] for rows in model._visible.values() for row in rows}
    from desktop.trees import ARTIST_TRACK_ROLE
    view = window.artists_view
    return {view.topLevelItem(at).child(child).data(0, ARTIST_TRACK_ROLE)
            for at in range(view.topLevelItemCount())
            if not view.topLevelItem(at).isHidden()
            for child in range(view.topLevelItem(at).childCount())
            if not view.topLevelItem(at).child(child).isHidden()}


def measure(app, interaction: Interaction, *, paint, preparation_ready=lambda: True, timeout_ms=30_000):
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest

    interaction.prepare()
    await_ready(preparation_ready, timeout_ms=timeout_ms, label=interaction.name + ' preparation')
    app.processEvents()
    timer = QTimer()
    timer.setInterval(2)
    gaps = []
    last = time.perf_counter()

    def heartbeat():
        nonlocal last
        now = time.perf_counter()
        gaps.append((now - last) * 1000)
        last = now

    timer.timeout.connect(heartbeat)
    timer.start()
    QTest.qWait(4)
    gaps.clear()
    last = time.perf_counter()
    started = last
    cpu_started = time.process_time()
    try:
        interaction.dispatch()
        returned = (time.perf_counter() - started) * 1000
        await_ready(interaction.ready, timeout_ms=timeout_ms, label=interaction.name)
        app.processEvents()
        if paint().isNull():
            raise RuntimeError(f'{interaction.name}: complete paint proxy is unavailable')
        complete = (time.perf_counter() - started) * 1000
        cpu = (time.process_time() - cpu_started) * 1000
        heartbeat()
        QTest.qWait(4)
        sample = dict(request_return_ms=returned, complete_paint_proxy_ms=complete,
                      max_event_gap_ms=max(gaps), cpu_ms=cpu, event_gaps_ms=list(gaps),
                      complete_surface=True)
        if interaction.verify() is not True:
            raise RuntimeError(f'{interaction.name}: complete result failed its independent oracle')
        sample['rss_bytes'] = rss_bytes()
        return sample
    finally:
        timer.stop()
        interaction.finish()


def browser_interactions(window, library, custom, app, retained):
    from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
    from desktop.model import COLUMNS
    from desktop.trees import PATH_ROLE, RB_NODE_ROLE

    def table_ready(count):
        return window.model.rowCount() == count

    def native(playlist):
        item = window._find_tree_item(playlist.display_path, playlist.pid)
        if item is None:
            raise RuntimeError('Generated native playlist is absent from sidebar')
        if item.data(0, PATH_ROLE) != playlist.display_path or item.data(0, RB_NODE_ROLE) != playlist.pid:
            raise RuntimeError('Native sidebar identity differs from its generated source')
        window._on_rb_select(item, None)

    def collection():
        window.search.setText('')
        window.table.sortByColumn(-1, Qt.AscendingOrder)
        window._show_collection()
        window._view_key = 'sb:Collection'
        window.body_stack.setCurrentIndex(0)

    def seat():
        collection()
        window.table.setCurrentIndex(window.model.index(0, 0))
        window.table.selectRow(0)

    def exact(expected):
        return [row['id'] for row in window.model._rows] == expected

    def native_exact(playlist, expected):
        if not exact(expected):
            return False
        if playlist.pid == 'smart':
            return True
        return all(row.get('_native_membership', {}).get('ID') == f'{playlist.pid}-{index}'
                   and row['_native_membership']['ContentID'] == identity
                   for index, (row, identity) in enumerate(zip(window.model._rows, expected, strict=True)))

    all_ids = list(library.tracks_by_id)
    newest = list(reversed(all_ids))
    result = [Interaction('collection', window._show_collection,
                          prepare=lambda: (collection(), window._show_artists()),
                          ready=lambda: table_ready(len(all_ids)), verify=lambda: exact(newest)),
              Interaction('artists', window._show_artists, prepare=collection,
                          verify=lambda: window.stack.currentIndex() == 2
                              and visible_artist_ids(window) == set(all_ids))]
    for playlist in library.playlists:
        expected = list(reversed(playlist.keys)) if playlist.pid == 'smart' else playlist.keys
        result.append(Interaction('playlist:' + playlist.pid, lambda p=playlist: native(p),
            prepare=collection, ready=lambda n=len(expected): table_ready(n),
            verify=lambda p=playlist, ids=expected: native_exact(p, ids)))
    result.append(Interaction('playlist:local', lambda: window._show_custom('Local'),
        prepare=collection, ready=lambda: table_ready(len(custom['Local'])),
        verify=lambda: exact(custom['Local'])))

    for query in ('benchmarkneedle', 'group017', 'absent-probe', ''):
        expected = {track.track_id for index, track in enumerate(library.tracks_by_id.values())
                    if query == '' or query == 'benchmarkneedle' and index % 97 == 0
                    or query == 'group017' and index % 300 == 17}
        def prepare_search(q=query):
            collection()
            if q == '':
                window.search.setText('benchmarkneedle')
                app.processEvents()
        result.append(Interaction('search:' + (query or 'clear'),
            lambda q=query: window.search.setText(q), prepare=prepare_search,
            ready=lambda n=len(expected): table_ready(n), kind='search',
            verify=lambda ids=expected: {row['id'] for row in window.model._rows} == ids
                and visible_artist_ids(window) == ids))

    uncached = {'next': 0, 'identity': None}

    def new_query():
        index = uncached['next'] % len(all_ids)
        uncached['next'] += 1
        uncached['identity'] = all_ids[index]
        window.search.setText(f'{index:06d}')

    result.append(Interaction('search:new_query', new_query, prepare=collection,
        ready=lambda: table_ready(1), kind='search',
        verify=lambda: {row['id'] for row in window.model._rows} == {uncached['identity']}
            and visible_artist_ids(window) == {uncached['identity']}))

    title = next(index for index, column in enumerate(COLUMNS) if column[0] == 'title')
    result.append(Interaction('sort:title', lambda: window.table.sortByColumn(title, Qt.AscendingOrder),
        prepare=lambda: (collection(), window.table.sortByColumn(-1, Qt.AscendingOrder)),
        verify=lambda: exact(all_ids)))
    result.append(Interaction('selection:single', lambda: window.table.selectRow(1), prepare=seat,
        verify=lambda: [index.row() for index in window.table.selectionModel().selectedRows()] == [1]))
    result.append(Interaction('selection:multiple', lambda: window.table.selectionModel().select(
        window.model.index(1, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows), prepare=seat,
        verify=lambda: {index.row() for index in window.table.selectionModel().selectedRows()} == {0, 1}))
    result.append(Interaction('settings:open', window._open_settings, prepare=collection,
        verify=lambda: window.body_stack.currentIndex() == 1, finish=window._close_settings))
    for index in range(window._settings_tabs.count()):
        result.append(Interaction('settings:tab:' + window._settings_tabs.tabText(index),
            lambda at=index: window._settings_tabs.setCurrentIndex(at),
            prepare=lambda at=index: (window._open_settings(),
                window._settings_tabs.setCurrentIndex((at + 1) % window._settings_tabs.count())),
            verify=lambda at=index: window._settings_tabs.currentIndex() == at,
            finish=window._close_settings))

    def popup(menu, position):
        retained.append(menu)
        menu.popup(position)

    def info(dialog):
        retained.append(dialog)
        dialog.prepare_artwork()
        if not dialog._art_ready or dialog._art_invalid:
            raise RuntimeError('Track Info artwork did not become complete before its first frame')
        dialog.show()

    def popup_verify():
        return bool(retained and retained[-1].isVisible())

    def dismiss():
        while retained:
            widget = retained.pop()
            widget.close()
            if hasattr(widget, '_owner'):
                widget._owner.drain()
            widget.deleteLater()
        app.processEvents()

    with_menu = mock.patch('desktop.app.exec_transient_menu', side_effect=popup)
    with_info = mock.patch('desktop.track_info._exec_info', side_effect=info)
    # Caller owns these patches until all interactions have finished.
    retained.patches = (with_menu, with_info)
    result.extend([
        Interaction('menu:track', lambda: window._table_context(
            window.table.visualRect(window.model.index(0, 0)).center()),
            prepare=seat, verify=popup_verify, finish=dismiss),
        Interaction('menu:columns', lambda: window._header_menu(QPoint(10, 10)),
            prepare=seat, verify=popup_verify, finish=dismiss),
        Interaction('track_info:open', window._open_track_info,
            prepare=seat, ready=popup_verify, verify=popup_verify, finish=dismiss),
        Interaction('prep:quantize_preference', window.quantize_btn.click,
            prepare=seat, verify=lambda: window.player_bar.quantize_enabled
                == window.quantize_btn.isChecked(), kind='preference'),
    ])
    if window.player_bar.current_track():
        result.append(Interaction('navigation:refresh', window._update_player_navigation, prepare=collection,
            verify=lambda: window.player_bar.previous_btn.isEnabled() and window.player_bar.next_btn.isEnabled()))
        stamps = []

        def prepare_stamp():
            collection()
            window.table.selectRow(window.model.rowCount() - 1)

        def stamp():
            stamps.append(window._playback_selection_stamp())

        result.append(Interaction('navigation:selection_stamp', stamp, prepare=prepare_stamp,
            verify=lambda: bool(stamps and stamps[-1][1] == ('table', 'sb:Collection')
                and stamps[-1][3] == ('track', all_ids[0], 0))))
    return result


class RetainedWidgets(list):
    patches: tuple = ()


def device_interactions(window, area):
    from desktop.devices import DeviceFacts
    from desktop.usb_device_view import UsbPlaylist, UsbSnapshot
    from desktop.usb_preferences import USB_TABS
    from soundbox.device_profile import DeviceProfile
    from soundbox.stock_ipod_info import (StockIpodSnapshot, StockIpodTrackSnapshot,
        StockIpodPlaylistEntry, StockIpodPlaylistSnapshot)

    root = area / 'generated-usb'
    root.mkdir()
    facts = DeviceFacts(capacity_bytes=1_000_000_000, free_bytes=900_000_000,
                        volume_uuid='generated-device', filesystem_name='exFAT', writable=True)
    snapshot = UsbSnapshot(root, root.stat().st_dev, facts,
        playlists=(UsbPlaylist('Generated', 'Generated.m3u8',
            tuple((f'Song {index}', f'/Music/{index}.wav') for index in range(1000))),))
    profile = DeviceProfile('generic_usb', 'Generated USB', 'exfat', False, False, False, False, False)
    pages = window.usb_device_pages
    pages.set_snapshot(snapshot, name='Generated USB', profile=profile,
                       free=facts.free_bytes, drift=None)

    def prepare(index):
        window.body_stack.setCurrentIndex(0)
        window.stack.setCurrentIndex(1)
        window.device_content_stack.setCurrentIndex(2)
        pages.set_page((index + 1) % len(USB_TABS))

    result = [Interaction('device:usb:' + name, lambda at=index: pages.set_page(at),
        prepare=lambda at=index: prepare(at),
        verify=lambda at=index: pages.stack.currentIndex() == at)
        for index, name in enumerate(USB_TABS)]
    stock_tracks = tuple(StockIpodTrackSnapshot(track_id=index + 1, dbid=index + 1,
        title=f'Song {index}', artist='Generated Artist', album='', genre='', filetype='WAV',
        size=100_000, length_ms=180_000, bitrate_kbps=1411, sample_rate=44_100,
        play_count=0, skip_count=0, rating=0, last_played=0, last_skipped=0,
        location=f':iPod_Control:Music:F00:{index}.wav', pending_plays=0, pending_skips=0)
        for index in range(1000))
    stock_snapshot = StockIpodSnapshot(target=area / 'generated-stock', volume_name='Generated iPod',
        volume_uuid='generated-stock', filesystem='msdos', protocol='USB', device_identifier='',
        writable=False, capacity_bytes=1_000_000_000, free_bytes=900_000_000,
        model='', model_source='', family='', generation='', identity_key='generated-stock',
        database_id=1, library_persistent_id=1, database_version=0, checksum_scheme=0,
        database_sha256='b' * 64, media_bytes=100_000_000, pending_playback_records=0,
        playback_status='Generated', recovery_count=0, tracks=stock_tracks,
        playlists=(StockIpodPlaylistSnapshot(1, 'Generated', 'Playlist', False,
            tuple(StockIpodPlaylistEntry(track.dbid, track.title, track.artist) for track in stock_tracks)),))
    stock = window.stock_ipod_pages
    stock.set_snapshot(stock_snapshot)

    def prepare_stock(index):
        window.body_stack.setCurrentIndex(0)
        window.stack.setCurrentIndex(1)
        window.device_content_stack.setCurrentIndex(1)
        stock.set_page((index + 1) % 3)

    result.extend(Interaction('device:stock:' + name, lambda at=index: stock.set_page(at),
        prepare=lambda at=index: prepare_stock(at),
        verify=lambda at=index: stock.stack.currentIndex() == at)
        for index, name in enumerate(('Overview', 'Songs', 'Playlists')))
    return result


def summarize_interactions(samples, runs):
    result = {}
    for name, entries in samples.items():
        first, *repeated = entries
        if len(repeated) != runs:
            raise ValueError('Missing repeat samples')
        result[name] = dict(kind=first['kind'], first_use=first, repeated=repeated,
            summary={metric: distribution([sample[metric] for sample in repeated]) for metric in METRICS})
    return result


def acceptance(interactions, runs):
    violations = []
    for name, value in interactions.items():
        summary = value['summary']
        paint_limit = TARGETS['search_p95_ms'] if value['kind'] == 'search' else TARGETS['prepared_paint_p95_ms']
        for metric, observed, target in (
                ('handler_p95_ms', summary['request_return_ms']['p95_ms'], TARGETS['handler_p95_ms']),
                ('complete_paint_p95_ms', summary['complete_paint_proxy_ms']['p95_ms'], paint_limit),
                ('max_event_gap_ms', summary['max_event_gap_ms']['maximum_ms'], TARGETS['max_event_gap_ms'])):
            if observed > target:
                violations.append(dict(interaction=name, metric=metric, observed_ms=observed, target_ms=target))
    return dict(qualified_repetitions=runs >= 30, measured_targets_met=not violations,
                violations=violations, scope='Measured repeat samples only; unmeasured areas are not qualified')


def run_size(count, runs, area, *, actions=None, navigation='loaded'):
    from PySide6.QtCore import QCoreApplication, QEvent
    from desktop.app import MainWindow
    from soundbox.providers import Providers
    from scripts.benchmark_finishing import qt_environment
    from desktop.playback_navigation import Entry, Order, song_pin, source_scope

    library, custom = generated_library(area, count)
    source_hash = hashlib.sha256(Path(library.source).read_bytes()).hexdigest()
    samples = {}
    memory = []
    with qt_environment(area) as app, ExitStack() as guards:
        guards.enter_context(mock.patch.object(MainWindow, '_refresh_devices'))
        guards.enter_context(mock.patch.object(MainWindow, '_poll_devices'))
        guards.enter_context(mock.patch('soundbox.rekordbox_db.load_live',
            side_effect=AssertionError('Live source reads are forbidden in the responsiveness probe')))
        started = time.perf_counter()
        window = MainWindow(providers=Providers('public'), isolated_dir=area / 'data')
        constructed_ms = (time.perf_counter() - started) * 1000
        retained = RetainedWidgets()
        try:
            started = time.perf_counter()
            window.lib = library
            window.custom = custom
            window._apply_loaded_library()
            window._show_collection()
            window.resize(1200, 800)
            window.show()
            app.processEvents()
            projection_ms = (time.perf_counter() - started) * 1000
            if window.model.rowCount() != count:
                raise RuntimeError('Initial Collection is incomplete')
            proxy = dict(loaded=navigation == 'loaded', audible=False)
            if navigation == 'loaded':
                track = library.tracks_by_id[str(count // 2 + 1)]
                window.player_bar._track_id = track.track_id
                window.player_bar._src_path = str(track.path)
                cursor = Order(source_scope(library), ('table', 'sb:Collection'),
                    (Entry(('track', track.track_id, 0), song_pin(track)),)).cursor(0)
                window._navigation().committed = cursor
                proxy.update(track_id=track.track_id, source_valid=cursor.order.valid(library, 0))
                window._update_player_navigation()
            interactions = browser_interactions(window, library, custom, app, retained)
            for patch in retained.patches:
                guards.enter_context(patch)
            interactions.extend(device_interactions(window, area))
            for interaction in interactions:
                ready = interaction.ready
                interaction.ready = lambda ready=ready: browser_ready(window) and ready()
            if actions is not None:
                selected = set(actions)
                available = {interaction.name for interaction in interactions}
                if selected - available:
                    raise ValueError('Unknown interactions: ' + ', '.join(sorted(selected - available)))
                interactions = [interaction for interaction in interactions if interaction.name in selected]
            for iteration in range(runs + 1):
                if proxy['loaded'] and window.player_bar.current_track() != proxy['track_id']:
                    raise RuntimeError('Loaded navigation proxy lost its exact current track')
                for interaction in interactions:
                    sample = measure(app, interaction,
                        paint=lambda: retained[-1].grab() if retained else window.grab(),
                        preparation_ready=lambda: browser_ready(window))
                    samples.setdefault(interaction.name, []).append(dict(iteration=iteration,
                        kind=interaction.kind, phase='first_use' if iteration == 0 else 'repeat', **sample))
                memory.append(memory_sample(window, iteration))
            if hashlib.sha256(Path(library.source).read_bytes()).hexdigest() != source_hash:
                raise RuntimeError('Generated source sentinel changed during presentation measurements')
            summary = summarize_interactions(samples, runs)
            return dict(scope='generated-source-complete-desktop-paint-proxy', tracks=count,
                native_playlist_entries=len(library.playlists[0].keys), device_playlist_entries=1000,
                construction_ms=constructed_ms, initial_projection_ms=projection_ms,
                interactions=summary, memory=memory, acceptance=acceptance(summary, runs),
                navigation_proxy=proxy,
                source_sentinel_unchanged=True, unmeasured=UNMEASURED,
                limits=['Qt grab is a complete paint proxy, not compositor first-pixel timing.',
                        'Handler calls exclude physical pointer delivery and operating-system caches are not flushed.',
                        'Generated metadata and missing media; no real source, account, device or audible playback.',
                        'Menus/dialogs use production construction with nonmodal presentation; no command is selected.',
                        'Per-interaction RSS is desktop-only; cycle memory includes exact owned query/cache/native-reader PIDs.'])
        finally:
            for widget in retained:
                widget.close()
                widget.deleteLater()
            window._navigation().committed = None
            window.player_bar._track_id = None
            window.player_bar._src_path = ''
            window.shutdown()
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()


def validate_report(report):
    if report.get('schema') != 1 or report.get('scope') != 'soundbox-responsiveness':
        raise ValueError('Unsupported responsiveness report')
    for field in ('source_sha256', 'probe_sha256'):
        value = report.get(field)
        if not isinstance(value, str) or len(value) != 64 or any(char not in '0123456789abcdef' for char in value):
            raise ValueError('Missing exact source/probe fingerprint')
    if report.get('source_sha256_after') != report['source_sha256']:
        raise ValueError('Production source changed during measurement')
    runs = report.get('runs')
    if type(runs) is not int or runs < 1 or not report.get('workloads'):
        raise ValueError('Missing workload observations')
    for workload in report['workloads']:
        if (workload.get('source_sentinel_unchanged') is not True
                or type(workload.get('tracks')) is not int or workload['tracks'] < 4
                or not workload.get('interactions') or workload.get('unmeasured') != UNMEASURED):
            raise ValueError('Incomplete workload scope or source preservation evidence')
        proxy = workload.get('navigation_proxy')
        if (type(proxy) is not dict or type(proxy.get('loaded')) is not bool or proxy.get('audible') is not False
                or proxy['loaded'] and (proxy.get('source_valid') is not True or not proxy.get('track_id'))):
            raise ValueError('Missing exact loaded/unloaded navigation scope')
        if len(workload.get('memory', [])) != runs + 1:
            raise ValueError('Missing repeated-navigation memory samples')
        for iteration, sample in enumerate(workload['memory']):
            if (sample.get('iteration') != iteration or type(sample.get('rss_bytes')) is not int
                    or sample['rss_bytes'] <= 0 or type(sample.get('pid')) is not int or sample['pid'] <= 0
                    or type(sample.get('helpers')) is not dict
                    or set(sample['helpers']) - {'browser_query', 'cache', 'native_reader'}):
                raise ValueError('Invalid repeated-navigation memory observation')
            pids = {sample['pid']}
            total = sample['rss_bytes']
            for helper in sample['helpers'].values():
                if (type(helper.get('pid')) is not int or helper['pid'] <= 0 or helper['pid'] in pids
                        or type(helper.get('running')) is not bool or type(helper.get('rss_bytes')) is not int
                        or helper['rss_bytes'] < 0 or helper['running'] and helper['rss_bytes'] == 0
                        or not helper['running'] and helper['rss_bytes'] != 0):
                    raise ValueError('Invalid owned-helper memory observation')
                pids.add(helper['pid'])
                total += helper['rss_bytes']
            if sample.get('aggregate_rss_bytes') != total:
                raise ValueError('Aggregate memory omits an owned process')
        for value in workload['interactions'].values():
            if len(value.get('repeated', [])) != runs or value.get('kind') not in ('prepared', 'search', 'preference'):
                raise ValueError('Missing repeated interaction observations')
            for phase, entries in (('first_use', [value.get('first_use', {})]), ('repeat', value['repeated'])):
                for sample in entries:
                    if sample.get('phase') != phase or sample.get('complete_surface') is not True:
                        raise ValueError('Partial or mislabeled interaction observation')
                    for metric in METRICS:
                        distribution([sample.get(metric)])
                    gaps = sample.get('event_gaps_ms')
                    distribution(gaps)
                    if (max(gaps) != sample['max_event_gap_ms'] or type(sample.get('rss_bytes')) is not int
                            or sample['rss_bytes'] <= 0):
                        raise ValueError('Missing heartbeat or resident-memory evidence')
            for metric in METRICS:
                if value.get('summary', {}).get(metric) != distribution([sample[metric] for sample in value['repeated']]):
                    raise ValueError('Summary differs from retained raw observations')
        if workload.get('acceptance') != acceptance(workload['interactions'], runs):
            raise ValueError('Acceptance differs from retained measurements')


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--tracks', nargs='+', type=int, default=[10_000, 100_000])
    parser.add_argument('--runs', type=int, default=30)
    parser.add_argument('--actions', nargs='+', help='Exact interaction names; selected-only coverage is recorded')
    parser.add_argument('--navigation', choices=('loaded', 'unloaded'), default='loaded',
                        help='Default uses a pinned current-cursor proxy without loading or playing audio')
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 1 <= args.runs <= 1000 or any(not 4 <= count <= 100_000 for count in args.tracks):
        parser.error('Use1..1000 repeat samples and4..100000 tracks')
    if len(set(args.tracks)) != len(args.tracks) or args.child and len(args.tracks) != 1:
        parser.error('Each size must be unique; a child measures exactly one size')
    return args


def main(argv=None):
    args = arguments(argv)
    if sys.platform != 'darwin':
        raise RuntimeError('Responsiveness measurements require the supported macOS/Cocoa platform')
    from scripts.build_composition import source_fingerprint
    from desktop.native_deck import native_library_path
    from PySide6.QtCore import qVersion

    os.environ.setdefault('QT_QPA_PLATFORM', 'cocoa')
    before = source_fingerprint()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.child:
        with tempfile.TemporaryDirectory(prefix='soundbox-responsiveness-') as temporary:
            workloads = [run_size(args.tracks[0], args.runs, Path(temporary),
                                  actions=args.actions, navigation=args.navigation)]
    else:
        workloads = []
        with tempfile.TemporaryDirectory(prefix='soundbox-responsiveness-reports-') as temporary:
            for count in args.tracks:
                output = Path(temporary) / f'{count}.json'
                command = [sys.executable, str(Path(__file__).resolve()), '--child', '--out', str(output),
                           '--tracks', str(count), '--runs', str(args.runs), '--navigation', args.navigation]
                if args.actions:
                    command.extend(['--actions', *args.actions])
                completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                           timeout=max(300, args.runs * 20))
                if completed.returncode:
                    raise RuntimeError(f'{count}-track probe failed:\n' + completed.stdout[-2000:] + completed.stderr[-4000:])
                child = json.loads(output.read_text())
                validate_report(child)
                if child['source_sha256'] != before:
                    raise ValueError('Workload source differs from the parent source')
                workloads.extend(child['workloads'])
                print(f'{count} tracks: complete', flush=True)
    native = native_library_path()
    report = dict(schema=1, scope='soundbox-responsiveness', source_sha256=before,
        source_sha256_after=source_fingerprint(), probe_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        python=sys.version, qt=qVersion(),
        native_library_sha256=hashlib.sha256(native.read_bytes()).hexdigest() if native else None,
        machine=dict(system=platform.system(), release=platform.release(), machine=platform.machine()),
        runs=args.runs, selected_actions=args.actions, targets=TARGETS, workloads=workloads)
    validate_report(report)
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    print('Report:', args.out)


if __name__ == '__main__':
    main()

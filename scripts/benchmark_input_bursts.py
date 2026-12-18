"""Replay overlapping UI input in a disposable SoundBox window.

Run with .venv/bin/python -m scripts.benchmark_input_bursts --out report.json
Timing includes event processing between inputs. Only the last result of each
burst must settle. No live sources, mounted devices or global input injection.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import random
import sys
import tempfile
from time import perf_counter
from unittest import mock

from scripts.build_composition import source_fingerprint
from scripts.benchmark_responsiveness import (
    Interaction, RetainedWidgets, await_ready, browser_interactions,
    browser_ready, device_interactions, generated_library,
)


def replay(window, actions, seed, rounds, report):
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    rng = random.Random(seed)
    table = window.table
    view = table.viewport()

    def wheel(direction):
        point = view.rect().center()
        event = QWheelEvent(point, view.mapToGlobal(point), QPoint(0, direction * 65),
                            QPoint(0, direction * 120), Qt.NoButton, Qt.NoModifier,
                            Qt.ScrollUpdate, False)
        QApplication.sendEvent(view, event)

    def key(keycode, modifiers=Qt.NoModifier):
        return lambda: QTest.keyClick(table, keycode, modifiers)

    def click_row():
        index = window.model.index(1, table.columnAt(10))
        table.scrollTo(index)
        QTest.mouseClick(view, Qt.LeftButton, pos=table.visualRect(index).center())

    actions['selection:single'].dispatch = click_row
    actions.update({
        'scroll-up': Interaction('scroll-up', lambda: wheel(1)),
        'scroll-down': Interaction('scroll-down', lambda: wheel(-1)),
        'extend': Interaction('extend', key(Qt.Key_Down, Qt.ShiftModifier)),
        'page': Interaction('page', key(Qt.Key_PageDown)),
        'all': Interaction('all', window._select_all_browser_tracks),
        'clear': Interaction('clear', table.clearSelection),
        'type': Interaction('type', lambda: QTest.keyClicks(window.search, 'group017')),
        'erase': Interaction('erase', lambda: QTest.keyClick(window.search, Qt.Key_Backspace)),
        'unsort': Interaction('unsort', lambda: table.sortByColumn(-1, Qt.AscendingOrder)),
    })

    def burst(name, choices, last, *, ending=()):
        final = actions[last]
        final.prepare()
        await_ready(lambda: browser_ready(window), timeout_ms=15000, label=name)
        QTest.qWait(50)
        sequence = []
        for _ in range(rounds):
            sequence.extend(rng.sample(choices, len(choices)))
        sequence.extend(ending)
        sequence.append(last)
        report[name] = dict(sequence=sequence, verified=False)
        samples = []
        gaps = []
        previous = perf_counter()

        def pulse():
            nonlocal previous
            now = perf_counter()
            gaps.append(((now - previous) * 1000, len(samples)))
            previous = now

        timer = QTimer()
        timer.setTimerType(Qt.PreciseTimer)
        timer.timeout.connect(pulse)
        timer.start(2)
        try:
            for action in sequence:
                start = perf_counter()
                actions[action].dispatch()
                samples.append((perf_counter() - start) * 1000)
                QTest.qWait(5)
            await_ready(lambda: browser_ready(window) and final.ready(),
                        timeout_ms=15000, label=name)
            QTest.qWait(100)
            pulse()
            timer.stop()
            valid = browser_ready(window) and final.ready() and final.verify()
            gap, index = max(gaps)
            stalls = [dict(ms=ms, after=at) for ms, at in gaps if ms > 50]
            report[name].update(dispatch_ms=samples, max_gap_ms=gap, gaps_over_50_ms=stalls,
                                gap_after=index, verified=valid)
            print(name, 'worst dispatch', sequence[samples.index(max(samples))],
                  round(max(samples), 1), 'ms, gap', round(gap, 1), 'ms, verified', valid, flush=True)
            if not valid:
                raise RuntimeError(f'{name}: incorrect final result')
        finally:
            timer.stop()
            final.finish()

    # All selections go through the app command, including tag aggregation
    # and identity diagnostics. Keep raw controller dispatch times separate
    # from delayed timer callbacks caused by later painting and worker work.
    burst('selection', ['scroll-up', 'scroll-down', 'page', 'extend', 'all', 'clear'],
          'selection:single')
    burst('search', ['type', 'erase', 'search:clear', 'search:absent-probe',
                     'search:group017', 'scroll-down', 'sort:title', 'unsort'],
          'search:benchmarkneedle')
    burst('navigation', ['artists', 'collection', 'playlist:local', 'playlist:full',
                         'playlist:smart', 'scroll-up', 'playlist:ordinary'], 'playlist:ordinary')
    burst('mixed', ['search:group017', 'search:absent-probe', 'search:clear', 'artists',
                    'collection', 'playlist:ordinary', 'playlist:smart', 'playlist:local',
                    'sort:title', 'unsort', 'page', 'scroll-up', 'extend', 'clear'],
          'search:group017', ending=('collection', 'unsort', 'search:clear'))
    # No loaded media here. Exercise the real preference handlers and
    # cross-check control state after rapid keyboard and selection changes.
    deck = window.player_bar
    controls = ['wave.zoom_in', 'wave.zoom_out', 'wave.BLUE', 'wave.RGB', 'wave.3BAND',
                'grid.quantize', 'cues.hot_page', 'cues.memory_page']
    for command in controls:
        actions[command] = Interaction(command, lambda c=command: window._dispatch_keyboard_action(c))
    actions['wave.RGB'].prepare = actions['selection:single'].prepare
    actions['wave.RGB'].verify = lambda: (
        deck._waveform_mode == 'RGB' and deck.cue_panel.pages.currentIndex() == 0
        and deck.quantize_enabled == window.quantize_btn.isChecked())
    burst('controls', [*controls, 'page', 'extend', 'scroll-down'],
          'wave.RGB', ending=('cues.hot_page',))
    for prefix in ('settings:tab:', 'device:usb:', 'device:stock:'):
        choices = [name for name in actions if name.startswith(prefix)]
        burst(prefix.rstrip(':'), choices, choices[0])

    def select_filtered():
        window._select_all_browser_tracks()

    def filtered_ready():
        return browser_ready(window) and actions['search:benchmarkneedle'].ready()

    def prepare_filtered():
        actions['search:benchmarkneedle'].prepare()
        actions['search:benchmarkneedle'].dispatch()
        await_ready(filtered_ready, timeout_ms=15000, label='filtered selection')

    def verify_filtered():
        return (actions['search:benchmarkneedle'].verify()
                and window._selected_ids() == [row['id'] for row in window.model._rows])

    actions['select-results'] = Interaction('select-results', select_filtered, prepare=prepare_filtered,
                                             ready=filtered_ready, verify=verify_filtered)
    burst('filtered', ['all', 'clear', 'scroll-down', 'page', 'extend', 'scroll-up'],
          'select-results')


def run(area, args, report):
    from scripts.benchmark_finishing import qt_environment
    from desktop.app import MainWindow
    from soundbox.providers import Providers
    from PySide6.QtCore import QCoreApplication, QEvent

    library, custom = generated_library(area, args.tracks)
    if args.tags:
        from soundbox.library import LibraryTag
        library.source_tags = [LibraryTag(str(i), f'Tag {i}', source_uuid=f'tag-{i}')
                               for i in range(args.tags)]
        for index, track in enumerate(library.tracks_by_id.values()):
            track.source_tag_ids = [str(index % args.tags)]
    sentinel = Path(library.source).read_bytes()
    with qt_environment(area) as app, ExitStack() as guards:
        guards.enter_context(mock.patch.object(MainWindow, '_refresh_devices'))
        guards.enter_context(mock.patch.object(MainWindow, '_poll_devices'))
        guards.enter_context(mock.patch('soundbox.rekordbox_db.load_live',
                                        side_effect=AssertionError('Live read forbidden')))
        errors = []

        def record_error(kind, value, traceback):
            errors.append(str(value))
            sys.__excepthook__(kind, value, traceback)

        guards.enter_context(mock.patch.object(sys, 'excepthook', record_error))
        window = MainWindow(providers=Providers('public'), isolated_dir=area / 'data')
        try:
            window.lib = library
            window.custom = custom
            window._apply_loaded_library()
            window._show_collection()
            window.resize(1200, 800)
            window.show()
            app.processEvents()
            retained = RetainedWidgets()
            actions = browser_interactions(window, library, custom, app, retained)
            for patch in retained.patches:
                guards.enter_context(patch)
            actions.extend(device_interactions(window, area))
            replay(window, {a.name: a for a in actions}, args.seed, args.rounds, report)
        finally:
            window.shutdown()
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()
        if errors:
            raise RuntimeError(errors)
    if Path(library.source).read_bytes() != sentinel:
        raise RuntimeError('Generated source sentinel changed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--tracks', type=int, default=10000)
    parser.add_argument('--tags', type=int, default=0)
    parser.add_argument('--seed', type=int, default=239)
    parser.add_argument('--rounds', type=int, default=8)
    args = parser.parse_args()
    if not 1000 <= args.tracks <= 100000 or not 1 <= args.rounds <= 100:
        parser.error('Use 1000–100000 tracks and 1–100 rounds')
    if not 0 <= args.tags <= 256:
        parser.error('Use 0–256 tags')
    report = dict(tracks=args.tracks, tags=args.tags, rounds=args.rounds, seed=args.seed, bursts={})
    report.update(complete=False, source_sha256=source_fingerprint(),
                  probe_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='soundbox-bursts-') as directory:
            run(Path(directory), args, report['bursts'])
        if source_fingerprint() != report['source_sha256']:
            raise RuntimeError('Application inputs changed during replay')
        report['complete'] = True
    finally:
        args.out.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()

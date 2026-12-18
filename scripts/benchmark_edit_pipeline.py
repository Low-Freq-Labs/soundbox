"""Rapid edit pressure over generated MainWindow/state and native-store fixtures.

No real application, library, account or device is opened. The GUI component uses
an inert decoder and generated source sentinel; native metadata/cue/grid timing is
reported separately over disposable encrypted stores. These scopes are explicit.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / 'tests'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

FIELDS = ('title', 'artist', 'album', 'genre', 'year', 'comments', 'rating', 'label', 'color', 'key')
GRID_ACTIONS = ('shift+', 'shift-', 'double', 'halve', 'downbeat', 'bpm')
COMPONENTS = ('gui', 'metadata', 'native_prep')


def distribution(values):
    if not values or any(type(value) not in (float, int) or not math.isfinite(value) or value < 0 for value in values):
        raise ValueError('Expected finite nonnegative pressure observations')
    ordered = sorted(values)
    return dict(count=len(values), median_ms=statistics.median(ordered),
                p95_ms=ordered[math.ceil(len(ordered) * .95) - 1],
                p99_ms=ordered[math.ceil(len(ordered) * .99) - 1],
                minimum_ms=ordered[0], maximum_ms=ordered[-1])


def action_plan(rounds: int, seed: int = 193) -> list[dict]:
    """All requested edit kinds in deterministic mixed orders and track revisits."""
    if not 1 <= rounds <= 20:
        raise ValueError('Pressure rounds must be between1 and20')
    randomizer = random.Random(seed)
    result = []
    for index in range(rounds):
        actions = []
        for track in ('7', '8'):
            actions.extend(dict(track=track, kind='cue', page=page, slot=slot, round=index)
                           for page in ('hot', 'memory') for slot in range(8))
            actions.extend(dict(track=track, kind='grid', operation=operation, round=index)
                           for operation in GRID_ACTIONS)
            actions.extend(dict(track=track, kind='metadata', field=field, round=index)
                           for field in FIELDS)
        randomizer.shuffle(actions)
        # Rotate the first edit family across runs instead of assuming one safe
        # privileged order. The remaining choices and revisits stay shuffled.
        first_kind = ('grid', 'cue', 'metadata')[index % 3]
        first = next(at for at, action in enumerate(actions) if action['kind'] == first_kind)
        actions[0], actions[first] = actions[first], actions[0]
        result.extend(actions)
    return result


def metadata_value(field, iteration, track):
    if field == 'year':return str(2026 + iteration)
    if field == 'rating':return str(3 + iteration % 3)
    if field == 'key':return '701' if iteration % 2 == 0 else '700'
    if field == 'color':return '7' if iteration % 2 == 0 else '5'
    return f'Pressure {field} {track} {iteration}'


class Heartbeat:
    def __init__(self):
        from PySide6.QtCore import QTimer
        self.gaps = []
        self.last = time.perf_counter()
        self.timer = QTimer()
        self.timer.setInterval(2)
        self.timer.timeout.connect(self.tick)

    def tick(self):
        now = time.perf_counter()
        self.gaps.append((now - self.last) * 1000)
        self.last = now

    def start(self):
        self.last = time.perf_counter()
        self.timer.start()

    def stop(self):
        self.tick()
        self.timer.stop()
        return dict(samples_ms=self.gaps, summary=distribution(self.gaps),
                    scope='Natural Qt heartbeats during dispatch, paint and local worker drain; oracle replay follows')


def measure_gesture(app, window, dispatch, capture=lambda: None):
    """Time production dispatch and Qt paint before any independent oracle work."""
    before = time.perf_counter()
    accepted = dispatch()
    returned = (time.perf_counter() - before) * 1000
    snapshot_started = time.perf_counter()
    immediate = capture()
    snapshot_ms = (time.perf_counter() - snapshot_started) * 1000
    app.processEvents()
    painted = not window.grab().isNull()
    elapsed = (time.perf_counter() - before) * 1000
    return dict(accepted=accepted, immediate=immediate, started_at=before, request_return_ms=returned,
                feedback_proxy_ms=elapsed, painted=painted, snapshot_ms=snapshot_ms)


def wait_until(app, predicate, *, seconds=30):
    from PySide6.QtCore import QEventLoop, QTimer
    if predicate():return
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(2)
    timeout = QTimer()
    timeout.setSingleShot(True)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.timeout.connect(loop.quit)
    poll.start()
    timeout.start(round(seconds * 1000))
    loop.exec()
    poll.stop()
    timeout.stop()
    if not predicate():raise RuntimeError('Pressure fixture did not drain before its bounded deadline')


def timed_gate(hold_ms):
    entered = threading.Event()
    release = threading.Event()
    timer = None
    lock = threading.Lock()

    def hold_once():
        nonlocal timer
        with lock:
            if entered.is_set():return
            entered.set()
            timer = threading.Timer(hold_ms / 1000, release.set)
            timer.start()
        if not release.wait(10):raise RuntimeError('Pressure hold did not release')

    def close():
        release.set()
        if timer is not None:timer.join()
    return hold_once, entered, release, close


def effective_metadata(controller, track):
    """Display overlays may omit a successfully acknowledged unchanged value."""
    from soundbox.metadata_fields import field_contract
    related = dict(title=track.name, artist=track.artist, album=track.info.get('album', ''),
                   genre=track.genre, label=track.info.get('label', ''))
    raw = track.source_metadata_raw
    effective = {field: related[field] if field in related else
                 '' if raw.get(field_contract(field).column) is None else str(raw[field_contract(field).column])
                 for field in FIELDS}
    result = {**effective, **controller.display_fields(track)}
    # A Key browser cell uses Camelot text, while the durable editor intent
    # retains the exact catalog ID (aliases can share the same display label).
    result['key'] = str(raw.get('KeyID', '0'))
    for job in getattr(controller, 'pending', []):
        if job.get('local_id') == track.track_id:
            for row in job.get('request', {}).get('fields', []):
                if row['field'] == 'key':result['key'] = row['value']
    return result


def metadata_feedback(controller, track, field, value, catalogs):
    if field != 'key':return effective_metadata(controller, track).get(field) == value
    from soundbox import metadata_catalog
    selected = [row for row in catalogs.get('key', []) if row['ID'] == value]
    if len(selected) != 1:return False
    wanted = metadata_catalog.label('key', selected[0])
    return controller.display_fields(track).get('key', track.key) == wanted


def replay_gui_events(original, events, previews, tracks, catalogs):
    """Independent musical/metadata oracles run only after the timed burst ends."""
    from soundbox import prep_edits
    expected = deepcopy(original)
    metadata_values = {}
    for event, preview in zip(events, previews, strict=True):
        tid = event['track']
        cues, grid, metadata_fields = preview
        accepted = event['accepted']
        if event['kind'] == 'cue':
            if accepted:
                expected[tid] = prep_edits.operation(expected[tid], 'cue', event['cue_operation'],
                    page=event['page'], slot=event['slot'], position=event['value'])
            actual = prep_edits.cues(cues)
            event['visible_pending'] = actual == expected[tid]['cues']
            event['preview_sha256'] = prep_edits.digest(actual)
        elif event['kind'] == 'grid':
            operation = 'shift' if event['operation'] in ('shift+', 'shift-') else event['operation']
            if accepted:expected[tid] = prep_edits.operation(expected[tid], 'grid', operation, event['value'])
            actual = [list(row) for row in grid]
            event['visible_pending'] = accepted and actual == expected[tid]['grid']
            event['preview_sha256'] = prep_edits.digest(actual)
            event['preview_rows'] = len(actual)
        else:
            if accepted:metadata_values.setdefault(tid, {})[event['field']] = event['value']
            captured = SimpleNamespace(pending=(), display_fields=lambda _track: metadata_fields)
            event['visible_pending'] = metadata_feedback(captured, tracks[tid], event['field'], event['value'], catalogs)
    return expected, metadata_values


def configure_ordinary_profiles(controller, schema=None, data_root=None):
    """Declare only existing qualified profiles over generated disposable stores."""
    from soundbox import rekordbox_metadata_field_store as native
    from soundbox import rekordbox_ordinary_scalar as scalar, rekordbox_ordinary_related as related
    from soundbox import rekordbox_ordinary_text as text
    mapping = {**dict.fromkeys(scalar.FIELDS, scalar.PROFILE),
               **dict.fromkeys(related.FIELDS, related.PROFILE), **dict.fromkeys(text.FIELDS, text.PROFILE)}
    route = controller.whole_saves
    route.profile_capabilities = lambda _lib: {(name, profile): None for name, profile in mapping.items()}
    route.profile_selector = lambda _lib, _track, names, _capabilities: {name: mapping[name] for name in names}
    def factory(lib, field, *, profile):
        if schema is None:raise AssertionError('GUI pressure must not dispatch native SQL')
        authority = native.FieldAuthority(str(lib.source), lib.source_library_id, schema, field,
            profile, True, format=native.profile_formats(profile)[2])
        return native.SourceMetadataFieldStore(authority, data_root)
    route.profile_factory = factory


def prepare_gui_metadata(case):
    """Synthetic prepared cells for GUI admission; source dispatch stays held."""
    from desktop.metadata_controller import MetadataController
    from soundbox import metadata_cleanup_policy

    w = case.window
    w.metadata_controller.stop()
    controller = MetadataController(w, field_store_factory=lambda *_args: (_ for _ in ()).throw(
        AssertionError('GUI-only pressure must not invoke a native store')))
    controller.timer.blockSignals(True)
    case.enterContext(mock.patch.object(controller, 'schedule'))
    w.metadata_controller = controller
    configure_ordinary_profiles(controller)
    w.settings = metadata_cleanup_policy.with_choice(w.settings, w.lib, 'original')
    w.lib.metadata_cleanup_enabled = False
    w.lib.source_metadata_catalogs = {
        'key': [dict(ID=identity, ScaleName=name, Seq=int(identity), UUID='key-' + identity, rb_local_deleted=0)
                for identity, name in (('700', 'Am'), ('701', 'Em'))],
        'color': [dict(ID=identity, Commnt=name, ColorCode=int(identity), SortKey=int(identity),
                       UUID='color-' + identity, rb_local_deleted=0)
                  for identity, name in (('5', 'Green'), ('7', 'Blue'))]}
    for tid in ('7', '8'):
        track = w.lib.tracks_by_id[tid]
        track.source_metadata_raw = dict(Title=track.name, ArtistID='', AlbumID='', GenreID='', LabelID=None,
            ReleaseYear=0, Commnt='Original comment', Rating=0, ColorID='5', KeyID='700',
            Analysed=105, rb_local_deleted=0, rb_local_synced=0, rb_data_status=0,
            rb_local_data_status=0, usn=None)
        track.info.update(album='', genre='', label='', comments='Original comment', color='5')
        track.year = '0'
        track.rating = '0'
        track.key = '8A'
    w._save_state()
    return controller


def install_inert_load_grid(case, track_id):
    """The inert decoder skips waveform delivery; install the real prep view."""
    window = case.window
    view = window.prep_controller.grid_view(track_id)
    if view is None:raise RuntimeError('Inert load has no complete prepared grid')
    track = window.lib.tracks_by_id[track_id]
    window.player_bar.refresh_live_grid(track_id, track.path, *view)
    if [list(row) for row in window.player_bar.wave._beats] != [list(row) for row in view[0]]:
        raise RuntimeError('Inert load did not publish its selected track grid')


def gui_component(args):
    from PySide6.QtCore import QCoreApplication, QEvent
    from tests.test_prep_grid_fast_path import PrepGridFastPath
    from soundbox import prep_edits
    from soundbox.state_repository import read_state
    from desktop.metadata_controller import KEY as METADATA_KEY

    PrepGridFastPath.setUpClass()
    case = PrepGridFastPath()
    case.setUp()
    holds = []
    try:
        # Keep both generated tracks writable, with independent existing jobs.
        case.close_window()
        case.jobs[1]['error'] = ''
        if args.grid_rows != 64:
            duration = args.grid_rows * 60 / 128
            case.rows = [[i % 4 + 1, 39 + round(i * 60000 / 128), 128.0] for i in range(args.grid_rows)]
            for job in case.jobs:
                job['grid'] = deepcopy(case.rows)
                job['duration'] = duration
                job['operations'] = []
                updated = prep_edits.operation(job, 'grid', 'shift', 1)
                job.clear(); job.update(updated)
            for record in case.initial['settings']['analysis_results'].values():
                record.update(beats=deepcopy(case.rows), duration=duration)
        if args.browser_tracks > 2:
            from soundbox.library import Track
            for index in range(100, args.browser_tracks + 98):
                tid = str(index)
                case.library.tracks_by_id[tid] = Track(tid, f'Pressure browser {index:06d}',
                    f'Pressure artist {index % 300:03d}', (case.root / f'missing-{index}.wav').as_uri())
        case.initial['settings'][prep_edits.KEY] = deepcopy(case.jobs)
        case.repository.save(case.initial)
        case.window = case.make_window()
        w = case.window
        metadata = prepare_gui_metadata(case)
        notices = []
        case.enterContext(mock.patch.object(w, '_flash_status', side_effect=lambda message, *_: notices.append(str(message))))
        w._prepare_artists()
        w._show_collection()
        if w.model.rowCount() != args.browser_tracks:raise RuntimeError('Browser fixture lost rows')
        w.resize(1240, 800)
        w.show()
        case.app.processEvents()
        # Pin both generated occurrences before the burst. A deferred browser
        # lookup can outlive the fixture decoder and open the sentinel as audio.
        cursors = {tid: w._browser_cursor(tid) for tid in ('7', '8')}
        if any(cursor is None for cursor in cursors.values()):
            raise RuntimeError('Missing generated browser occurrence')
        case.open_track('7', occurrence=cursors['7'])
        case.wait(lambda: w.prep_controller.prepared_grid_selection('7') is not None)
        if w.prep_controller.prepared_grid_selection('7') is None:
            raise RuntimeError('Prepared fast-prefix fixture is not ready')
        install_inert_load_grid(case, '7')
        original = {job['track_id']: deepcopy(job) for job in w.prep_controller.pending}
        expected = deepcopy(original)
        expected_metadata = {}
        events = []
        previews = []
        commits = []
        admitted_preparations = []
        prepared_results = {}
        durable_preparations = {}
        lane = w.prep_controller.state_lane
        admit_preparation = lane.admit_preparation

        def observed_preparation(*values, **options):
            accepted = admit_preparation(*values, **options)
            if accepted:
                admitted_preparations.append(lane.queue[-1]['gesture'].operation_id)
            return accepted

        def prepared_feedback(identity, job):
            selected = w.player_bar.current_track() == job['track_id']
            painted = not w.grab().isNull() if selected else None
            prepared_results[identity] = dict(job=job, prepared_at=time.perf_counter(),
                selected=selected, painted=painted)

        lane.gesture_prepared.connect(prepared_feedback)
        lane.gesture_durable.connect(lambda identity: durable_preparations.update({identity: time.perf_counter()}))
        case.enterContext(mock.patch.object(lane, 'admit_preparation', side_effect=observed_preparation))
        hold, entered, release, close_hold = timed_gate(args.hold_ms)
        holds.append(close_hold)
        repository = case.repository
        owner_thread = threading.get_ident()
        commit_record = repository.commit_prep_record_update
        commit_patch = repository.commit_patch
        def observed_record(update, **kwargs):
            started = time.perf_counter()
            hold()
            result = commit_record(update, **kwargs)
            commits.append(dict(kind='prep-record', started=started, finished=time.perf_counter()))
            return result
        def observed_patch(patch, **kwargs):
            started = time.perf_counter()
            hold()
            result = commit_patch(patch, **kwargs)
            commits.append(dict(kind='patch', started=started, finished=time.perf_counter()))
            return result
        case.enterContext(mock.patch.object(repository, 'commit_prep_record_update', side_effect=observed_record))
        case.enterContext(mock.patch.object(repository, 'commit_patch', side_effect=observed_patch))
        heartbeat = Heartbeat()
        heartbeat.start()
        started = time.perf_counter()
        plans = [dict(track='7', kind='grid', operation=operation, round=0, scenario='prepared-fast-prefix')
                 for operation in ('shift+', 'double')] + action_plan(args.rounds, args.seed)
        switches = []
        for index, action in enumerate(plans):
            tid = action['track']
            if w.player_bar.current_track() != tid:
                at = time.perf_counter()
                case.open_track(tid, occurrence=cursors[tid])
                install_inert_load_grid(case, tid)
                switches.append(dict(track=tid, elapsed_ms=(time.perf_counter() - at) * 1000))
            pb = w.player_bar
            pb._dur = round(expected[tid]['duration'] * 1000)
            position = 1000 + (index % 20) * 100
            pb.player.setPosition(position)
            pb._pos = position
            pb.wave._position_ms = position
            selection_ready = w.prep_controller.prepared_grid_selection(tid) is not None
            fast_supported = w.prep_controller.state_lane.supports_fast()
            lane_kinds = [row['kind'] for row in w.prep_controller.state_lane.queue]
            notice_count = len(notices)
            value = None
            if action['kind'] == 'cue':
                action = dict(action)
                existing = [cue for cue in w.prep_controller.cue_rows(tid) if cue['kind'] == action['page']]
                action['slot'] = len(existing) if action['page'] == 'memory' and len(existing) < 8 else action['slot']
                operation = 'delete' if any(cue['slot'] == action['slot'] for cue in existing) else 'add'
                action['cue_operation'] = operation
                value = position
                dispatch = lambda: w._edit_cue(action['page'], action['slot'], operation)
            elif action['kind'] == 'grid':
                name = action['operation']
                operation = 'shift' if name in ('shift+', 'shift-') else name
                value = 1 if name == 'shift+' else -1 if name == 'shift-' else position if name == 'downbeat' else 12800 if name == 'bpm' else 0
                dispatch = lambda: w._edit_grid(operation, value, track_id=tid)
            else:
                value = metadata_value(action['field'], action['round'], tid)
                dispatch = lambda: metadata.enqueue(tid, {action['field']: value},
                    catalogs=w.lib.source_metadata_catalogs)
            preparation_count = len(admitted_preparations)
            measured = measure_gesture(case.app, w, dispatch,
                capture=lambda: (pb._live_cues, pb.wave._beats,
                    dict(metadata.display_fields(w.lib.tracks_by_id[tid])) if action['kind'] == 'metadata' else {}))
            accepted = measured['accepted']
            returned = measured['request_return_ms']
            elapsed = measured['feedback_proxy_ms']
            painted = measured['painted']
            previews.append(measured['immediate'])
            preparation_id = (admitted_preparations[-1]
                              if len(admitted_preparations) != preparation_count else None)
            events.append(dict(index=index, **action, value=value, accepted=accepted is True,
                               preparation_id=preparation_id, dispatched_at=measured['started_at'],
                               feedback_mode='async-complete-preview' if preparation_id else 'immediate-preview',
                               visible_pending=None, painted=painted, request_return_ms=returned, snapshot_ms=measured['snapshot_ms'],
                               refusal_reason=(notices[-1] if len(notices) > notice_count else 'Control refused without a new status') if not accepted else '',
                               feedback_proxy_ms=elapsed, native_depth=len(w.prep_controller.pending),
                               metadata_depth=len(metadata.pending),
                               metadata_admission_depth=len(getattr(getattr(metadata, 'admission', None), 'staged', ())),
                               canonical_owned=bool(w.prep_controller.admission_pending),
                               state_lane_depth=len(w.prep_controller.state_lane.queue),
                               selection_ready=selection_ready, fast_supported=fast_supported,
                               prior_lane_kinds=lane_kinds, browser_rows=w.model.rowCount(),
                               hold_entered=entered.is_set(), hold_released=release.is_set()))
        release.set()
        wait_until(case.app, lambda: not w.prep_controller.admission_pending
            and not bool(getattr(metadata, 'admission_pending', False))
            and not bool(getattr(w._state_committer, 'pending', False)), seconds=60)
        heartbeat_result = heartbeat.stop()
        timed_duration_ms = (time.perf_counter() - started) * 1000
        oracle_started = time.perf_counter()
        immediate_events = [dict(event) for event in events]
        replay_gui_events(original, immediate_events, previews,
                          w.lib.tracks_by_id, w.lib.source_metadata_catalogs)
        for event, immediate in zip(events, immediate_events, strict=True):
            event['immediate_preview_matches'] = immediate['visible_pending']
        for index, event in enumerate(events):
            identity = event.get('preparation_id')
            if identity is None:
                continue
            prepared = prepared_results.get(identity)
            durable = durable_preparations.get(identity)
            if prepared is None or durable is None:
                errors = {track: str(error) for track, error in w.prep_controller.errors.items()}
                retained = [str(error) for _row, error in lane.failed]
                raise RuntimeError('Accepted asynchronous prep lacks complete preview or canonical acknowledgement: '
                                   + identity + '; errors=' + repr(errors) + '; retained=' + repr(retained))
            job = prepared['job']
            previews[index] = (job['cues'], job['grid'], previews[index][2])
            event['prepared_feedback_ms'] = (prepared['prepared_at'] - event['dispatched_at']) * 1000
            event['canonical_durable_ms'] = (durable - event['dispatched_at']) * 1000
            event['prepared_selected_track'] = prepared['selected']
            event['prepared_paint_proxy'] = prepared['painted']
        expected, expected_metadata = replay_gui_events(original, events, previews,
            w.lib.tracks_by_id, w.lib.source_metadata_catalogs)
        oracle_ms = (time.perf_counter() - oracle_started) * 1000
        saved = read_state(repository.path)
        rows = {job['track_id']: job for job in saved['settings'][prep_edits.KEY]}
        expected_state = {tid: dict(grid=job['grid'], cues=job['cues'],
                                   operations=[(op['kind'], op['operation']) for op in job['operations']])
                          for tid, job in expected.items()}
        actual_state = {tid: dict(grid=job['grid'], cues=job['cues'],
                                 operations=[(op['kind'], op['operation']) for op in job['operations']])
                        for tid, job in rows.items()}
        current_metadata = {tid: effective_metadata(metadata, w.lib.tracks_by_id[tid]) for tid in expected_metadata}
        overlays_match = all(all(current_metadata[tid].get(field) == value for field, value in values.items())
                             for tid, values in expected_metadata.items())
        overlays_match = overlays_match and saved['settings'].get(METADATA_KEY, []) == metadata.pending
        return dict(scope='actual-mainwindow-mixed-dispatch-and-canonical-admission',
            fixture='PrepGridFastPath, inert decoder and generated source sentinel; native dispatch held',
            events=events, switches=switches, heartbeat=heartbeat_result, oracle_replay_ms=oracle_ms,
            timed_duration_ms=timed_duration_ms,
            gesture_summary=distribution([row['request_return_ms'] for row in events]),
            feedback_summary=distribution([row['feedback_proxy_ms'] for row in events]),
            groups={kind: distribution([row['request_return_ms'] for row in events if row['kind'] == kind])
                    for kind in ('cue', 'grid', 'metadata')},
            committed_passes=[dict(kind=row['kind'], elapsed_ms=(row['finished'] - row['started']) * 1000)
                              for row in commits],
            duration_ms=(time.perf_counter() - started) * 1000, hold_ms=args.hold_ms,
            grid_rows=args.grid_rows, browser_tracks=args.browser_tracks,
            requested=len(events), accepted=sum(row['accepted'] for row in events),
            refused=[row for row in events if not row['accepted']],
            missing_immediate_feedback=[row for row in events
                                        if row['accepted'] and not row['immediate_preview_matches']],
            missing_complete_feedback=[row for row in events if row['accepted'] and not row['visible_pending']],
            async_preparation_count=len(admitted_preparations),
            feedback_endpoint='Immediate preview, or complete generation-bound async preview after worker preparation',
            prepared_feedback_summary=(distribution([row['prepared_feedback_ms'] for row in events
                if row.get('preparation_id')]) if admitted_preparations else None),
            canonical_durability_summary=(distribution([row['canonical_durable_ms'] for row in events
                if row.get('preparation_id')]) if admitted_preparations else None),
            exact_final_prep=actual_state == expected_state, exact_final_metadata=overlays_match,
            expected_metadata=expected_metadata, actual_metadata=current_metadata,
            metadata_pending=deepcopy(metadata.pending),
            canonical_metadata_settings={key: saved['settings'].get(key) for key in
                ('track_info', METADATA_KEY, 'metadata_field_tokens')},
            canonical_queue=rows, expected_state=expected_state, actual_state=actual_state,
            admission_errors=dict(w.prep_controller.errors),
            local_workers_drained=not w.prep_controller.admission_pending,
            gui_thread_unchanged=threading.get_ident() == owner_thread,
            native_sql_performed=False,
            limits=['Dispatch and synchronous Qt paint proxies, not physical human-input-to-pixel latency.',
                    'Independent oracle replay follows the timed burst and worker drain; no heartbeat windows are subtracted.',
                    'Immediate rows are retained at handler return. Async long-grid rows are retained from the actual complete preparation publication; prepared_feedback_ms and canonical_durable_ms retain that queue latency separately.',
                    'Async prepared paint proxies exist only while that gesture\'s track is still selected; other tracks retain complete model-preparation evidence without a display-latency claim.',
                    'Metadata feedback captures actual controller.display_fields(track) at handler return; observer cost is separately recorded, and Qt paint remains a proxy rather than screen OCR.',
                    'Native prep source is an inert sentinel; only local durable intentions are measured here.',
                    'The inert decoder skips waveform delivery; simulated loads use pinned browser occurrences and install actual prep.grid_view, with installation/verification included in switch time.',
                    'Metadata has generated prepared cells and held source dispatch; real native SQL is separate.'])
    finally:
        for close in holds:close()
        case.doCleanups()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def metadata_component(args):
    from PySide6.QtWidgets import QApplication
    from tests.test_metadata_save_controller import CompleteSaveController
    from soundbox import rekordbox_db, rekordbox_metadata_field_store as native, metadata_save as saves
    from soundbox.rekordbox_write import _connect
    from soundbox.state_repository import read_state
    from desktop.metadata_controller import KEY, ACKS

    CompleteSaveController.setUpClass()
    case = CompleteSaveController()
    case.setUp()
    holds = []
    try:
        case.catalog_source()
        connection = _connect(case.w.lib.source)
        try:connection.execute("UPDATE djmdContent SET KeyID='700',ColorID='5',Analysed=0,ReleaseYear=0,Rating=0")
        finally:connection.close()
        case.w.lib = rekordbox_db.load_live(case.w.lib.source, resolve_media_paths=False)
        case.tags.lib = case.w.lib
        controller = case.controller
        configure_ordinary_profiles(controller, case.case.schema, case.tags.data_root)
        notices = []
        case.enterContext(mock.patch.object(case.w, '_flash_status', side_effect=lambda message, *_: notices.append(str(message))))
        timeline = []
        acknowledgements = []
        samples = []
        hold, entered, release, close_hold = timed_gate(args.hold_ms)
        holds.append(close_hold)
        apply = native.SourceMetadataFieldStore.apply
        def observed_apply(store, request, **kwargs):
            before = time.perf_counter()
            canonical = read_state(case.w._state_repository.path)
            durable = any(row.get('request') == request
                for job in canonical['settings'].get(KEY, [])
                for row in job.get('request', {}).get('fields', []))
            if not durable:raise AssertionError('Native metadata request was not canonical before SQL')
            hold()
            result = apply(store, request, **kwargs)
            timeline.append(dict(field=request['field'], track=request['track_id'], phase='native-apply-readback',
                                 elapsed_ms=(time.perf_counter() - before) * 1000,
                                 operation_id=request['operation_id'], canonical_request_before_sql=durable))
            return result
        acknowledge = saves.acknowledge
        def observed_ack(save, **kwargs):
            row = saves.next_field(save)
            result = acknowledge(save, **kwargs)
            acknowledgements.append(dict(operation_id=row['operation_id'], field=row['field'],
                track=save['binding']['local_id'], value=str(row['value']), noop=row['noop']))
            return result
        heartbeat = Heartbeat()
        heartbeat.start()
        started = time.perf_counter()
        expected = {}
        with mock.patch.object(native.SourceMetadataFieldStore, 'apply', observed_apply), \
                mock.patch.object(saves, 'acknowledge', observed_ack):
            for iteration in range(args.rounds):
                actions = [dict(track=tid, field=field) for tid in ('1', '2', '3') for field in FIELDS]
                random.Random(args.seed + iteration).shuffle(actions)
                for action in actions:
                    value = metadata_value(action['field'], iteration, action['track'])
                    at = time.perf_counter()
                    accepted = controller.enqueue(action['track'], {action['field']: value},
                                                  catalogs=case.w.lib.source_metadata_catalogs)
                    elapsed = (time.perf_counter() - at) * 1000
                    visible = metadata_feedback(controller, case.w.lib.tracks_by_id[action['track']], action['field'], value, case.w.lib.source_metadata_catalogs)
                    admission = getattr(controller, 'admission', None)
                    staged = getattr(admission, 'staged', ())
                    admission_identity = staged[-1].identity if accepted and staged else None
                    samples.append(dict(**action, round=iteration, value=value, accepted=accepted is True,
                        visible_pending=visible, request_return_ms=elapsed,
                        admission_identity=admission_identity,
                        admission_depth=len(staged), canonical_depth=len(controller.pending),
                        refusal_reason=notices[-1] if not accepted and notices else '', queue_depth=len(controller.pending)+len(staged),
                        hold_entered=entered.is_set(), hold_released=release.is_set()))
                    if accepted:expected.setdefault(action['track'], {})[action['field']] = value
                    case.app.processEvents()
            release.set()
            wait_until(case.app, lambda: case.done() or any(job['error'] for job in controller.pending), seconds=180)
        heartbeat_result = heartbeat.stop()
        pending = deepcopy(controller.pending)
        raw = {}
        connection = _connect(case.w.lib.source, readonly=True)
        try:
            for tid in expected:
                cursor = connection.execute('SELECT * FROM djmdContent WHERE ID=?', (tid,))
                raw[tid] = dict(zip((row[0] for row in cursor.description), cursor.fetchone(), strict=True))
        finally:connection.close()
        final = {tid: dict(title=case.w.lib.tracks_by_id[tid].name,
                          artist=case.w.lib.tracks_by_id[tid].artist,
                          album=case.w.lib.tracks_by_id[tid].info.get('album', ''),
                          genre=case.w.lib.tracks_by_id[tid].genre,
                          label=case.w.lib.tracks_by_id[tid].info.get('label', ''),
                          year=str(raw[tid]['ReleaseYear']), comments=raw[tid]['Commnt'],
                          rating=str(raw[tid]['Rating']), color=raw[tid]['ColorID'], key=raw[tid]['KeyID'])
                 for tid in expected}
        canonical = read_state(case.w._state_repository.path)
        return dict(scope='generated-sqlcipher-metadata-controller-transaction-readback-ack',
            fixture='CompleteSaveController/MetadataBatch; actual controller, worker, native field stores and StateCommitter',
            samples=samples, native_timeline=timeline, acknowledgement_timeline=acknowledgements, heartbeat=heartbeat_result,
            gesture_summary=distribution([row['request_return_ms'] for row in samples]),
            native_summary=distribution([row['elapsed_ms'] for row in timeline]) if timeline else None,
            duration_ms=(time.perf_counter() - started) * 1000,
            requested=len(samples), accepted=sum(row['accepted'] for row in samples),
            refused=[row for row in samples if not row['accepted']], pending=pending,
            expected=expected, final=final, exact_final=final == expected,
            canonical_queue_empty=not canonical['settings'].get(KEY),
            canonical_ack_empty=not canonical['settings'].get(ACKS),
            workers_drained=case.done(),
            encrypted_source=not Path(case.w.lib.source).read_bytes().startswith(b'SQLite format 3'),
            limits=['Generated qualified authorities and closed-process observations; no live permission qualification.',
                    'Fixture host is a QWidget with real controllers, not a MainWindow pixel benchmark.',
                    'Native transaction elapsed includes store publication/readback; individual fsync/SQL subphases are not separately traced.'])
    finally:
        for close in holds:close()
        case.doCleanups()
        QApplication.instance().processEvents()


def native_prep_component(args):
    from PySide6.QtWidgets import QApplication
    from desktop.task_owner import TaskOwner
    from desktop.workers import OneShotTask
    from tests.test_rekordbox_cue_store import PilotCueTransactions
    from tests.test_rekordbox_grid_store import GridSourceTransactions
    from soundbox import rekordbox_cues, rekordbox_grid

    app = QApplication.instance() or QApplication([])
    host = QApplication.instance()
    owner = TaskOwner()
    cue_case = PilotCueTransactions()
    cue_case.setUp()
    grid_case = GridSourceTransactions()
    grid_case.setUp()
    grid_case.enable_manual_bpm()
    events = []
    heartbeat = Heartbeat()
    heartbeat.start()
    try:
        operations = [dict(kind='cue', page=page, slot=slot) for page in ('hot', 'memory') for slot in range(8)]
        operations += [dict(kind='grid', operation=operation) for operation in GRID_ACTIONS]
        random.Random(args.seed).shuffle(operations)
        for item in operations:
            received = []
            started = time.perf_counter()
            def work(item=item):
                before = time.perf_counter()
                if item['kind'] == 'cue':
                    state = cue_case.store.snapshot()
                    slot = item['slot']
                    if item['page'] == 'memory':
                        slot = sum(rekordbox_cues.cue_at_slot(state, 'memory', i) is not None for i in range(8))
                    request = cue_case.request(page=item['page'], slot=slot, position_ms=1000 + item['slot'] * 100)
                    cue_case.store.apply(request)
                    state = cue_case.store.snapshot()
                    exact = any((cue := rekordbox_cues.cue_at_slot(state, item['page'], i)) is not None and cue['InMsec'] == request.position_ms for i in range(8))
                else:
                    name = item['operation']
                    operation = 'shift' if name.startswith('shift') else name
                    value = 1 if name == 'shift+' else -1 if name == 'shift-' else 10009 if name == 'downbeat' else 12800 if name == 'bpm' else 0
                    snapshot = grid_case.store.snapshot()
                    request = grid_case.request(operation, value)
                    from soundbox.rekordbox_write import _connect
                    connection = _connect(grid_case.source, readonly=True)
                    try:
                        cursor = connection.execute("SELECT * FROM agentRegistry WHERE registry_id='localUpdateCount'")
                        counter = dict(zip((row[0] for row in cursor.description), cursor.fetchone(), strict=True))
                    finally:connection.close()
                    grid_case.store.apply(request)
                    receipt = json.loads(grid_case.store.completed.read_bytes())
                    delta = rekordbox_grid.plan_grid_edit(snapshot, counter, request, timestamp=receipt['timestamp'])
                    after = grid_case.store.snapshot()
                    exact = after.dat == delta.dat and after.ext == delta.ext
                    if delta.changes:exact = exact and after.track == delta.changes[0].after
                return dict(native_ms=(time.perf_counter() - before) * 1000, exact=exact)
            worker = OneShotTask(work, log_label='edit-pressure-native')
            def done(captured):
                if isinstance(captured.result, Exception):received.append(dict(error=str(captured.result)))
                else:received.append(captured.result)
            owner.adopt(worker, done)
            worker.start()
            wait_until(app, lambda: bool(received) and not owner.pending, seconds=60)
            events.append(dict(**item, elapsed_ms=(time.perf_counter() - started) * 1000, **received[0]))
        heartbeat_result = heartbeat.stop()
        return dict(scope='disposable-encrypted-native-cue-and-grid-transaction-proofs', events=events,
            heartbeat=heartbeat_result, timing_summary=distribution([row['elapsed_ms'] for row in events]),
            exact_cues_and_grid=all(row.get('exact') is True for row in events),
            native_grid_companion_unchanged=grid_case.extra_path.read_bytes() == b'never touch this companion',
            workers_drained=not owner.pending,
            limits=['Cue path uses actual PilotCueStore transactions; grid path uses actual PilotGridStore transactions on generated source.',
                    'These direct store timings do not include MainWindow/canonical prep queue ACK.',
                    'The full mixed GUI/canonical-pressure component is reported separately.'])
    finally:
        owner.drain()
        cue_case.doCleanups()
        grid_case.doCleanups()
        host.processEvents()


def validate_evidence(component, result):
    """Reject incomplete receipts while preserving baseline refusals as findings."""
    if component not in COMPONENTS or not isinstance(result, dict):
        raise ValueError('Unknown edit-pressure component')
    events = result.get('events' if component != 'metadata' else 'samples')
    if not events:raise ValueError('Missing edit pressure observations')
    for event in events:
        distribution([event['elapsed_ms' if component == 'native_prep' else 'request_return_ms']])
    distribution(result['heartbeat']['samples_ms'])
    if component == 'native_prep':
        if not result.get('exact_cues_and_grid') or not result.get('native_grid_companion_unchanged'):
            raise ValueError('Native cue/grid output differs from its exact candidate')
        return
    accepted = [event for event in events if event.get('accepted') is True]
    refused = [event for event in events if event.get('accepted') is not True]
    if result.get('requested') != len(events) or result.get('accepted') != len(accepted) or result.get('refused') != refused:
        raise ValueError('Pressure receipt lost accepted/refused accounting')
    if any(not event.get('refusal_reason') for event in refused):
        raise ValueError('An edit refusal needs its observed explanation')
    if component == 'gui':
        if not result.get('exact_final_prep') or not result.get('exact_final_metadata'):
            raise ValueError('Accepted GUI intentions differ from canonical final state')
        if not result.get('local_workers_drained') or result.get('admission_errors'):
            raise ValueError('GUI canonical writes failed or did not drain')
        for event in accepted:
            if not event.get('preparation_id'):
                continue
            if any(key not in event for key in ('prepared_feedback_ms', 'canonical_durable_ms')):
                raise ValueError('Asynchronous preparation needs complete feedback and durability endpoints')
            distribution([event['prepared_feedback_ms'], event['canonical_durable_ms']])
            if (not event.get('visible_pending') or event.get('prepared_paint_proxy') is False
                    or event['canonical_durable_ms'] < event['prepared_feedback_ms']):
                raise ValueError('Asynchronous preparation lost its complete preview or ordered acknowledgement')
    else:
        if not result.get('exact_final') or not result.get('workers_drained'):
            raise ValueError('Native metadata final state or worker drain is incomplete')
        if not result.get('canonical_queue_empty') or not result.get('canonical_ack_empty'):
            raise ValueError('Native metadata queue/ACK retirement is incomplete')
        wanted = [(event['track'], event['field'], str(event['value'])) for event in accepted]
        acknowledgements = result.get('acknowledgement_timeline', [])
        acknowledged = [(event['track'], event['field'], event['value']) for event in acknowledgements]
        if wanted != acknowledged:
            raise ValueError('Every accepted metadata value needs exact ordered readback acknowledgement')
        identities = [event['operation_id'] for event in acknowledgements]
        if len(set(identities)) != len(identities):
            raise ValueError('Metadata acknowledgement repeated an operation identity')
        # A captured no-op can become a write when an earlier queued revision
        # resolves its predecessor. Classify at readback, not at admission.
        sql_wanted = [event['operation_id'] for event in acknowledgements if not event['noop']]
        observed = [event['operation_id'] for event in result.get('native_timeline', [])]
        if sorted(sql_wanted) != sorted(observed):
            raise ValueError('Every dispatched non-noop metadata operation needs native readback evidence')
        if not all(event.get('canonical_request_before_sql') for event in result['native_timeline']):
            raise ValueError('Native SQL started before durable request capture')


def run(args):
    from PySide6.QtCore import QStandardPaths
    from scripts.build_composition import source_fingerprint
    QStandardPaths.setTestModeEnabled(True)
    before = source_fingerprint()
    result = globals()[args.child + '_component'](args)
    after = source_fingerprint()
    envelope = dict(schema=1, component=args.child, source_sha256=before, source_sha256_after=after,
                    probe_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), result=result)
    # Preserve a rejected run as evidence; an exception must never discard the
    # exact state/refusals needed to diagnose an endpoint mismatch.
    args.out.write_text(json.dumps(envelope, indent=2) + '\n')
    if before != after:raise RuntimeError('Source changed during edit-pressure measurement')
    validate_evidence(args.child, result)
    return envelope


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--seed', type=int, default=193)
    parser.add_argument('--hold-ms', type=int, default=200)
    parser.add_argument('--grid-rows', type=int, default=64)
    parser.add_argument('--browser-tracks', type=int, default=2)
    parser.add_argument('--component', choices=(*COMPONENTS, 'all'), default='all')
    parser.add_argument('--child', choices=COMPONENTS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 20 or not 0 <= args.hold_ms <= 2000 or not 64 <= args.grid_rows <= 20000 or not 2 <= args.browser_tracks <= 10000:
        parser.error('Use1..20 rounds and0..2000 hold milliseconds')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    if args.child:
        result = run(args)
    else:
        reports = {}
        parts = args.out.parent / (args.out.stem + '-parts')
        parts.mkdir(exist_ok=True)
        for component in COMPONENTS if args.component == 'all' else (args.component,):
            output = parts / (component + '.json')
            with (parts / (component + '.log')).open('w') as log:
                process = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--child', component,
                    '--out', str(output.resolve()), '--rounds', str(args.rounds), '--seed', str(args.seed),
                    '--hold-ms', str(args.hold_ms), '--grid-rows', str(args.grid_rows), '--browser-tracks', str(args.browser_tracks)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=600)
            if process.returncode:raise RuntimeError(f'{component} failed; inspect {parts / (component + ".log")}')
            reports[component] = json.loads(output.read_bytes())
            print(component + ': complete', flush=True)
        result = dict(schema=1, scope='isolated-edit-pipeline-pressure', components=reports)
    args.out.write_text(json.dumps(result, indent=2) + '\n')
    print('Report: ' + str(args.out), flush=True)


if __name__ == '__main__':main()

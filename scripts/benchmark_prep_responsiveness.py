"""Bounded-heap prep evidence over private generated two-hour native fixtures.

Complete jobs, actual waveform rows and cue previews spool on one joined writer.
Independent full-value replay follows timing, loading one witness at a time.
This measures fixture Qt paint proxies, not physical input, audio or native SQL.
The retained-history benchmark_edit_pipeline.py remains a separate stress probe.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import queue
import statistics
import sys
import tempfile
import threading
import time
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCENARIOS = ('empty_grid', 'empty_cue', 'empty_noop', 'existing_grid', 'empty_mixed', 'existing_mixed')
TARGETS = dict(handler_p95_ms=8.0, complete_prepared_paint_p95_ms=50.0, max_event_gap_ms=50.0)
GRID_ROWS = 15_360


def distribution(values):
    if not values or any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in values):
        raise ValueError('Expected finite nonnegative observations')
    ordered = sorted(values)
    return dict(count=len(values), median_ms=statistics.median(ordered),
                p95_ms=ordered[math.ceil(len(ordered) * .95) - 1],
                maximum_ms=ordered[-1], minimum_ms=ordered[0])


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def same_json(left, right):
    """Keep numeric types, negative zero and every retained field in the oracle."""
    return canonical(left) == canonical(right)


def json_chunks(value):
    """Full canonical JSON with bounded C-encoder batches for long beat arrays."""
    from soundbox.mutation_domain import FrozenDict, FrozenList
    if type(value) in (dict, FrozenDict):
        yield b'{'
        for index, key in enumerate(sorted(value)):
            if index:yield b','
            yield canonical(key) + b':'
            yield from json_chunks(value[key])
        yield b'}'
    elif type(value) in (list, FrozenList, tuple) and len(value) > 256:
        yield b'['
        for start in range(0, len(value), 256):
            if start:yield b','
            yield canonical(value[start:start + 256])[1:-1]
            time.sleep(0)
        yield b']'
    else:
        yield canonical(value)


def immutable_graph(value):
    """Writer-only finite graph check; no mutable descendants cross ownership."""
    from soundbox.mutation_domain import FrozenDict, FrozenList
    pending = [(value, False)]
    active, done = set(), set()
    count = 0
    while pending:
        item, leave = pending.pop()
        if leave:
            active.remove(id(item)); done.add(id(item))
            continue
        if item is None or type(item) in (str, bool, int):
            continue
        if type(item) is float:
            if not math.isfinite(item):raise ValueError('Nonfinite evidence scalar')
            continue
        if type(item) not in (FrozenDict, FrozenList, tuple):
            raise ValueError('Evidence owns immutable JSON snapshots only')
        if id(item) in active:raise ValueError('Cyclic evidence graph')
        if id(item) in done:continue
        active.add(id(item)); pending.append((item, True))
        if type(item) is FrozenDict:
            if any(type(key) is not str for key in item):raise ValueError('Evidence keys must be strings')
            pending.extend((child, False) for child in item.values())
        else:
            pending.extend((child, False) for child in item)
        count += 1
        if count > 2_000_000:raise ValueError('Evidence graph exceeds its bound')
        if count % 512 == 0:time.sleep(0)


@dataclass(frozen=True)
class EvidenceFrame:
    job: object
    waveform: object
    cues: object
    metadata: object
    wave_track: str


def freeze_callback_job(job):
    """Detach the joined producer's bounded no-op seed on the GUI owner.

    Changed jobs already arrive deeply frozen. A first no-op instead returns
    a private plain seed with bounded cue/epoch/operation branches and an
    existing immutable grid. Reuse that grid; never freeze a mutable large
    timeline or pass the producer's mutable containers to the evidence writer.
    This observation grants no source/canonical authority.
    """
    from soundbox.mutation_domain import FrozenDict, FrozenList
    if job is None or type(job) is FrozenDict:return job
    if type(job) is not dict:raise ValueError('Callback evidence requires a private plain or frozen job')
    active, memo = set(), {}
    remaining = 4096

    def detach(value, depth=0):
        nonlocal remaining
        if type(value) in (FrozenDict, FrozenList):return value
        remaining -= 1
        if remaining < 0 or depth > 32:
            raise ValueError('Mutable callback evidence exceeds its bounded GUI capture')
        if value is None or type(value) in (str, bool, int):return value
        if type(value) is float:
            if not math.isfinite(value):raise ValueError('Nonfinite callback evidence')
            return value
        if type(value) not in (dict, list, tuple):
            raise ValueError('Callback evidence cannot retain live or observed containers')
        identity = id(value)
        if identity in active:raise ValueError('Cyclic callback evidence')
        if identity in memo:return memo[identity]
        active.add(identity)
        if type(value) is dict:
            result = dict.__new__(FrozenDict)
            for key, child in value.items():
                if type(key) is not str:raise ValueError('Callback evidence keys must be strings')
                dict.__setitem__(result, key, detach(child, depth + 1))
        else:
            result = list.__new__(FrozenList)
            for child in value:list.append(result, detach(child, depth + 1))
        active.remove(identity)
        memo[identity] = result
        return result

    return detach(job)


class EvidenceWriter:
    """Bounded strong references; no worker ever touches widgets/live state."""
    def __init__(self, root, capacity=8):
        if type(capacity) is not int or not 1 <= capacity <= 64:
            raise ValueError('Evidence queue capacity must be1..64')
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.capacity = capacity
        self.queue = queue.Queue(capacity)
        self.lock = threading.Lock()
        self.error = None
        self.records = []
        self.pending = 0
        self.peak_pending = 0
        self.peak_queued = 0
        self.backpressure = []
        self.closed = False
        self.identities = set()
        self.spool_bytes = 0
        self.peak_spool_bytes = 0
        self.thread = threading.Thread(target=self._run, name='prep-evidence-writer', daemon=False)
        self.thread.start()

    def submit(self, identity, frame):
        from soundbox.mutation_domain import FrozenDict, FrozenList
        if (self.closed or type(identity) is not str or not identity or not identity.replace('-', '').isdigit()
                or type(frame) is not EvidenceFrame
                or frame.job is not None and type(frame.job) is not FrozenDict
                or type(frame.waveform) not in (FrozenList, tuple)
                or type(frame.cues) is not FrozenList or type(frame.metadata) is not FrozenDict):
            raise ValueError('Evidence needs an exact immutable owned frame and safe identity')
        started = time.perf_counter()
        blocked = False
        with self.lock:
            if self.error is not None:raise RuntimeError('Evidence writer failed') from self.error
            if identity in self.identities:raise ValueError('Evidence identity cannot overwrite a previous witness')
            self.identities.add(identity)
            self.pending += 1
            self.peak_pending = max(self.peak_pending, self.pending)
        try:
            while True:
                try:
                    self.queue.put((identity, frame), block=False)
                    self.peak_queued = max(self.peak_queued, self.queue.qsize())
                    break
                except queue.Full:
                    blocked = True
                    if self.error is not None:raise RuntimeError('Evidence writer failed') from self.error
                    # Never drop a witness. This measured backpressure fails
                    # qualification and remains inside the natural heartbeat.
                    time.sleep(.001)
        except Exception:
            with self.lock:self.pending -= 1
            raise
        elapsed = (time.perf_counter() - started) * 1000
        if blocked:self.backpressure.append(dict(identity=identity, elapsed_ms=elapsed))
        return elapsed

    def _write(self, identity, frame):
        values = (frame.job, frame.waveform, frame.cues, frame.metadata)
        started = time.perf_counter()
        immutable_graph(values)
        validated = time.perf_counter()
        payload = dict(job=frame.job, waveform=frame.waveform, cues=frame.cues,
                       metadata=frame.metadata, wave_track=frame.wave_track)
        digest = hashlib.sha256()
        size, write_seconds = 0, 0.0
        path = self.root / (identity + '.json')
        with path.open('wb') as output:
            pieces, buffered = [], 0
            for piece in json_chunks(payload):
                pieces.append(piece); buffered += len(piece)
                if buffered >= 65536:
                    raw = b''.join(pieces)
                    before = time.perf_counter(); output.write(raw); write_seconds += time.perf_counter() - before
                    digest.update(raw); size += len(raw)
                    pieces, buffered = [], 0
                    time.sleep(0)
            raw = b''.join(pieces)
            before = time.perf_counter(); output.write(raw); write_seconds += time.perf_counter() - before
            digest.update(raw); size += len(raw)
        finished = time.perf_counter()
        return dict(identity=identity, bytes=size, sha256=digest.hexdigest(),
                    validate_ms=(validated - started) * 1000,
                    serialize_ms=(finished - validated - write_seconds) * 1000,
                    write_ms=write_seconds * 1000, total_ms=(finished - started) * 1000)

    def _run(self):
        while True:
            item = self.queue.get()
            if item is None:
                self.queue.task_done();return
            identity, frame = item
            try:
                if self.error is None:
                    record = self._write(identity, frame)
                    self.records.append(record)
                    self.spool_bytes += record['bytes']
                    self.peak_spool_bytes = max(self.peak_spool_bytes, self.spool_bytes)
            except Exception as error:
                self.error = error
            finally:
                # Explicitly drop the last full graph before accepting another.
                del frame, item
                with self.lock:self.pending -= 1
                self.queue.task_done()

    def read(self, identity):
        if self.pending:raise RuntimeError('Join evidence before replay')
        return json.loads((self.root / (identity + '.json')).read_bytes())

    def close(self):
        if self.closed:return
        self.closed = True
        self.queue.put(None)
        self.thread.join()
        if self.error is not None:raise RuntimeError('Evidence writer failed') from self.error

    def retire(self, identities):
        """Discard only our completed private witnesses after full replay."""
        if self.pending:raise ValueError('Cannot retire evidence while its writer is active')
        for identity in identities:
            if identity not in self.identities:raise ValueError('Unknown private witness')
            path = self.root / (identity + '.json')
            self.spool_bytes -= path.stat().st_size
            path.unlink()
            expected = self.root / 'expected' / (identity + '.json')
            if expected.exists():expected.unlink()

    def receipt(self):
        return dict(capacity=self.capacity, peak_pending=self.peak_pending, peak_queued=self.peak_queued,
                    pending=self.pending, joined=not self.thread.is_alive(),
                    backpressure=self.backpressure, records=self.records,
                    current_spool_bytes=self.spool_bytes, peak_spool_bytes=self.peak_spool_bytes)


def capture_frame(window, metadata, *, job=None):
    from soundbox.mutation_domain import FrozenList, freeze_private_json
    from soundbox.prep_edits import cues
    beats = window.player_bar.wave._beats
    if type(beats) is not FrozenList:
        # WaveformBar historically copies the top-level list. Its immutable
        # rows can safely be pinned by an owned tuple; account for this copy.
        beats = tuple(beats)
        if any(type(row) not in (FrozenList, tuple) for row in beats):
            raise ValueError('Actual waveform evidence lacks immutable producer rows')
    tid = window.player_bar.current_track()
    fields = dict(metadata.display_fields(window.lib.tracks_by_id[tid])) if metadata is not None else {}
    return EvidenceFrame(freeze_callback_job(job), beats, freeze_private_json(cues(window.player_bar._live_cues)),
                         freeze_private_json(fields), tid)


def memory_sample(window, iteration):
    import psutil
    main = psutil.Process(os.getpid()).memory_info().rss
    helpers = {}
    seen = {os.getpid()}
    for label, service in (
        ('browser_query', getattr(getattr(window, '_browser_queries', None), 'service', None)),
        ('cache', getattr(window, '_cache_process', None)), ('native_reader', getattr(window, 'native_reader', None))):
        process = getattr(service, 'process', None) or getattr(getattr(service, 'worker', None), 'process', None)
        if process is None:continue
        if process.pid in seen:raise ValueError('Helper PID counted twice')
        seen.add(process.pid)
        running = process.poll() is None
        try:resident = psutil.Process(process.pid).memory_info().rss if running else 0
        except psutil.NoSuchProcess:
            if process.poll() is None:raise
            running, resident = False, 0
        helpers[label] = dict(pid=process.pid, running=running, rss_bytes=resident)
    return dict(iteration=iteration, pid=os.getpid(), rss_bytes=main, helpers=helpers,
                aggregate_rss_bytes=main + sum(row['rss_bytes'] for row in helpers.values()))


def action_plan(scenario, seed=193):
    from scripts.benchmark_edit_pipeline import action_plan as mixed
    if scenario not in SCENARIOS:raise ValueError('Unknown prep scenario')
    if scenario.endswith('mixed'):
        return [dict(track='7', kind='grid', operation=operation, round=0)
                for operation in ('shift+', 'double')] + mixed(1, seed)
    if scenario.endswith('_grid'):return [dict(track='7', kind='grid', operation='shift+', round=0)]
    return [dict(track='7', kind='cue', page='hot', slot=0, round=0,
                 forced_operation='delete' if scenario == 'empty_noop' else 'add')]


def seed_job(track, *, source, library_id, job_id, epoch, rows, kind):
    from soundbox.prep_edits import cues
    return dict(version=2, id=job_id, track_id=track.track_id, path=str(track.path), epoch=list(epoch),
                native_ready=True, sha256='', duration=7200.0, source=str(source), library_id=library_id,
                grid=deepcopy(rows) if kind == 'grid' else [], cues=cues(track.source_cues),
                operations=[], prepared=None, error='', native_id=track.native_id,
                source_uuid=track.source_uuid, native_path=str(track.native_path))


def replay_cycle(initial, events, timeline, writer, seeds, native_rows, final, metadata_controller, tracks, catalogs):
    """Full native musical replay and exact JSON, with bounded expected state."""
    from soundbox import prep_edits
    from scripts.benchmark_edit_pipeline import metadata_feedback, effective_metadata
    from desktop.metadata_controller import KEY as METADATA_KEY
    expected = deepcopy(initial)
    metadata_expected = {}
    expected_root = writer.root / 'expected'
    expected_root.mkdir(exist_ok=True)
    proofs = []
    cue_after = {}
    for event in events:
        tid = event['track']
        immediate = writer.read(event['immediate_witness'])
        if not event['accepted']:raise ValueError('A requested success control was refused: ' + event['refusal_reason'])
        if event['kind'] == 'metadata':
            metadata_expected.setdefault(tid, {})[event['field']] = event['value']
            proxy = type('CapturedMetadata', (), {'pending': (), 'display_fields': lambda _self, _track: immediate['metadata']})()
            if not metadata_feedback(proxy, tracks[tid], event['field'], event['value'], catalogs):
                raise ValueError('Immediate metadata preview differs from its original intention')
            continue
        before = expected.get(tid)
        original = deepcopy(before) if before is not None else deepcopy(seeds[tid])
        if event['kind'] == 'grid' and not original['grid']:original['grid'] = deepcopy(native_rows)
        if event['kind'] == 'grid':
            after = prep_edits.operation(original, 'grid', event['native_operation'], event['value'])
        else:
            after = prep_edits.operation(original, 'cue', event['cue_operation'],
                                        page=event['page'], slot=event['slot'], position=event['value'])
            if not same_json(immediate['cues'], after['cues']):
                raise ValueError('Immediate cue overlay differs from its original complete cue oracle')
            cue_after[event['immediate_witness']] = after['cues']
        if after['operations'] != original['operations']:
            after['operations'][-1]['id'] = event['operation_id']
            expected[tid] = after
        if not event.get('prepared_witness') or not event.get('durable_at'):
            raise ValueError('Every accepted prep gesture needs full preparation and durability evidence')
        prepared = writer.read(event['prepared_witness'])
        if not same_json(prepared['job'], after):
            raise ValueError('Complete prepared job differs from full native musical replay')
        (expected_root / (event['prepared_witness'] + '.json')).write_bytes(canonical(after))
        proofs.append(dict(index=event['index'], complete_job=True, immediate_cues=event['kind'] == 'cue'))
    # Replay actual display ownership independently of dispatch order. Only two
    # published grids survive; every full witness is loaded and compared once.
    published = {tid: deepcopy(initial[tid]['grid']) if tid in initial and initial[tid]['grid'] else deepcopy(native_rows)
                 for tid in tracks}
    visible_cues = {tid: deepcopy(initial[tid]['cues']) if tid in initial else prep_edits.cues(tracks[tid].source_cues)
                    for tid in tracks}
    immediate_events = {event['immediate_witness']: event for event in events}
    current = '7'
    for item in timeline:
        witness = writer.read(item['witness'])
        if item['kind'] == 'switch':current = item['track']
        if item['witness'] in cue_after:
            visible_cues[immediate_events[item['witness']]['track']] = cue_after[item['witness']]
        if item['kind'] == 'prepared':
            job = json.loads((expected_root / (item['witness'] + '.json')).read_bytes())
            if job['grid']:published[job['track_id']] = job['grid']
        if witness['wave_track'] != current or not same_json(witness['waveform'], published[current]):
            raise ValueError('Actual complete waveform grid differs from its independently replayed publication')
        if not same_json(witness['cues'], visible_cues[current]):
            raise ValueError('Actual complete cue preview differs from its independently replayed intention prefix')
    wanted = list(expected.values())
    if not same_json(final['settings'].get(prep_edits.KEY, []), wanted):
        raise ValueError('Exact final canonical prep JSON differs from full replay')
    for tid, fields in metadata_expected.items():
        actual = effective_metadata(metadata_controller, tracks[tid])
        if any(actual.get(field) != value for field, value in fields.items()):
            raise ValueError('Final complete metadata preview differs from replay')
    if not same_json(final['settings'].get(METADATA_KEY, []), metadata_controller.pending):
        raise ValueError('Canonical metadata queue differs from the owned pending intentions')
    return dict(full_job_proofs=proofs, complete_waveform_proofs=len(timeline), complete_cue_proofs=len(timeline), exact_final_prep=True,
                exact_final_metadata=True, canonical_prep_sha256=hashlib.sha256(canonical(wanted)).hexdigest())


class Fixture:
    """Existing safe MainWindow fixture; all media/source operations remain inert."""
    def __init__(self, scenario):
        from tests.test_prep_grid_fast_path import PrepGridFastPath
        from soundbox import prep_edits, analysis
        from desktop.state_commit import load_owned_prep_state
        from desktop.waveform_preparation import WaveformWorker
        from scripts.benchmark_edit_pipeline import prepare_gui_metadata
        self.kind = scenario
        PrepGridFastPath.setUpClass()
        self.case = PrepGridFastPath();self.case.setUp()
        case = self.case
        case.close_window()
        case.rows = [[index % 4 + 1, 39 + round(index * 60000 / 128), 128.0] for index in range(GRID_ROWS)]
        for job in case.jobs:
            job.update(grid=deepcopy(case.rows), duration=7200.0, operations=[], error='')
            updated = prep_edits.operation(job, 'grid', 'shift', 1)
            job.clear();job.update(updated)
        for record in case.initial['settings']['analysis_results'].values():
            record.update(beats=deepcopy(case.rows), duration=7200.0)
        case.initial['settings'][prep_edits.KEY] = deepcopy(case.jobs) if scenario.startswith('existing') else []
        case.repository.save(case.initial)
        case.window = case.make_window()
        self.window = case.window
        self.metadata = prepare_gui_metadata(case)
        self.baseline = read_private_state(case.repository)
        self.manifests = {}
        self.epochs = {}
        for tid, track in case.library.tracks_by_id.items():
            worker = WaveformWorker(str(track.path), '/generated/inert-native-analysis', track_id=tid)
            epoch = analysis.identity(track.path.stat());self.epochs[tid] = epoch
            self.manifests[tid] = worker._prepare_prep_manifest(
                dict(beats=case.rows, provenance={'grid': 'rekordbox'}), epoch)
            worker.deleteLater()
        self.window.resize(1240, 800);self.window.show();case.app.processEvents()
        self.window._prep_owned_queue = load_owned_prep_state(case.repository)[1]

    def reset(self):
        from desktop.state_commit import load_owned_prep_state
        from scripts.benchmark_edit_pipeline import wait_until
        w = self.window
        wait_until(self.case.app, lambda: not w.prep_controller.admission_pending
                   and not self.metadata.admission_pending and not getattr(w._state_committer, 'pending', False))
        self.case.repository.save(self.baseline)
        state, owned = load_owned_prep_state(self.case.repository)
        w.settings = state['settings'];w._prep_owned_queue = owned
        w.prep_controller._grid_selections.clear()
        w.prep_controller.errors.clear()
        lane = w.prep_controller.state_lane
        lane._native_seeds.clear();lane.staged.clear();lane.overlays.clear();lane.failed.clear()
        self.open('7')
        self.case.app.processEvents()

    def open(self, tid):
        from soundbox.mutation_domain import FrozenList
        w = self.window;pb = w.player_bar;track = w.lib.tracks_by_id[tid]
        # The fixture decoder is inert. Pin the real view to the selected source
        # and loaded generation, then install the complete prepared manifest.
        pb.reserve_load_request()
        pb._analysis_generation += 1;pb._track_id = tid;pb._src_path = str(track.path)
        pb._dur = 7_200_000;pb._native_error = '';pb._pending_autoplay = False
        pb._live_grid = None;pb.cue_panel._loaded = True
        pb._analysis_parts = dict(self.manifests[tid])
        pb.refresh_live_cues(tid, track.path, w.prep_controller.cue_rows(tid))
        view = w.prep_controller.grid_view(tid)
        if view is None:raise ValueError('Inert fixture load lost its complete grid')
        rows, bpm = view
        if type(rows) is not FrozenList:
            # The owned publication producer primes this exact immutable
            # snapshot. Fixture loads have no waveform worker of their own.
            rows = rows.frozen_snapshot()
        if w.prep_controller.job(tid) is not None and w.prep_controller.job(tid)['grid']:
            pb.refresh_live_grid(tid, track.path, rows, bpm)
        else:
            pb.wave.set_grid(rows)
            pb._beat_grid = pb.wave._beat_times

    def close(self):
        self.case.doCleanups()


def read_private_state(repository):
    from soundbox.state_repository import read_state
    return read_state(repository.path)


def run_cycle(fixture, scenario, iteration, writer, *, seed=193):
    from scripts.benchmark_edit_pipeline import Heartbeat, metadata_value, wait_until
    w = fixture.window;case = fixture.case;lane = w.prep_controller.state_lane
    fixture.reset()
    original = {job['track_id']: deepcopy(job) for job in w.prep_controller.pending}
    events, timeline, by_operation = [], [], {}
    callback_errors = []
    prefix = f'{iteration:04d}'
    serial = [0]
    captures = []

    def snapshot(kind, *, job=None, event=None, track=None):
        stamp = time.perf_counter()
        painted = not w.grab().isNull()
        painted_at = time.perf_counter()
        started = time.perf_counter()
        frame = capture_frame(w, fixture.metadata, job=job)
        captured_ms = (time.perf_counter() - started) * 1000
        identity = prefix + '-' + str(serial[0]);serial[0] += 1
        enqueue_ms = writer.submit(identity, frame)
        captures.append(dict(witness=identity, capture_ms=captured_ms, enqueue_ms=enqueue_ms))
        timeline.append(dict(kind=kind, witness=identity, track=track, at=stamp, painted=painted))
        if not painted:raise ValueError('Complete fixture paint proxy is null')
        return identity, stamp, painted_at

    def prepared(identity, job):
        try:
            event = by_operation.get(identity)
            if event is None:raise ValueError('Prepared callback lost its original gesture')
            witness, stamp, painted = snapshot('prepared', job=job, event=event)
            event.update(prepared_witness=witness, prepared_at=stamp, prepared_paint_at=painted,
                         prepared_selected=w.player_bar.current_track() == event['track'])
        except Exception as error:callback_errors.append(error)

    def durable(identity):
        event = by_operation.get(identity)
        if event is None:callback_errors.append(ValueError('Durability lost its original gesture'))
        else:event['durable_at'] = time.perf_counter()

    metadata_admitted = w._metadata_admitted
    def metadata_durable(tid, changes):
        stamp = time.perf_counter()
        matches = [event for event in events if event['kind'] == 'metadata' and event['track'] == tid
                   and event['accepted'] and 'durable_at' not in event
                   and changes == {event['field']: event['value']}]
        if len(matches) != 1:
            callback_errors.append(ValueError('Metadata acknowledgement lost its original exact scalar intention'))
        else:
            matches[0]['durable_at'] = stamp
            matches[0]['durability_endpoint'] = 'Exact original scalar intention in joined canonical _metadata_admitted callback'
        metadata_admitted(tid, changes)

    lane.gesture_prepared.connect(prepared);lane.gesture_durable.connect(durable)
    notices = []
    heartbeat = Heartbeat();heartbeat.start()
    started = time.perf_counter();cpu = time.process_time()
    try:
        with mock.patch.object(w, '_flash_status', side_effect=lambda message, *_: notices.append(str(message))), \
                mock.patch.object(w, '_metadata_admitted', side_effect=metadata_durable):
            for index, planned in enumerate(action_plan(scenario, seed)):
                action = dict(planned);tid = action['track']
                if w.player_bar.current_track() != tid:
                    fixture.open(tid);snapshot('switch', track=tid)
                pb = w.player_bar
                position = 1000 + index % 20 * 100
                pb.player.setPosition(position);pb._pos = position;pb.wave._position_ms = position
                if action['kind'] == 'cue':
                    existing = [cue for cue in w.prep_controller.cue_rows(tid) if cue['kind'] == action['page']]
                    if action['page'] == 'memory' and len(existing) < 8:action['slot'] = len(existing)
                    operation = action.get('forced_operation') or ('delete' if any(cue['slot'] == action['slot'] for cue in existing) else 'add')
                    action['cue_operation'] = operation
                    # Capture exact controller-bound positions without a native
                    # decoder clock; real panel controls still dispatch first.
                    value = position if operation == 'add' else None
                    dispatch = (lambda: w.prep_controller.request_cue(tid, action['page'], action['slot'], operation, value)
                                if action.get('forced_operation') == 'delete' else
                                w._edit_cue(action['page'], action['slot'], operation))
                elif action['kind'] == 'grid':
                    name = action['operation'];operation = 'shift' if name in ('shift+', 'shift-') else name
                    value = 1 if name == 'shift+' else -1 if name == 'shift-' else position if name == 'downbeat' else 12800 if name == 'bpm' else 0
                    action['native_operation'] = operation
                    dispatch = lambda: w._edit_grid(operation, value, track_id=tid)
                else:
                    value = metadata_value(action['field'], 0, tid)
                    dispatch = lambda: fixture.metadata.enqueue(tid, {action['field']: value}, catalogs=w.lib.source_metadata_catalogs)
                before = time.perf_counter();notice_count = len(notices)
                with mock.patch.object(pb, 'capture_grid_position', return_value=position), \
                        mock.patch.object(pb, 'capture_cue_position', return_value=position):accepted = dispatch()
                returned = time.perf_counter()
                event = dict(index=index, **action, value=value, accepted=accepted is True,
                             dispatched_at=before, request_return_ms=(returned - before) * 1000,
                             refusal_reason=notices[-1] if len(notices) > notice_count else 'No status from refused control')
                if action['kind'] != 'metadata' and accepted:
                    row = lane.queue[-1]
                    if row['kind'] != 'bulk':raise ValueError('Long-grid gesture escaped its complete async fixture route')
                    event['operation_id'] = row['gesture'].operation_id
                    event['job_id'] = row['job_id'];by_operation[event['operation_id']] = event
                events.append(event)
                witness, stamp, painted = snapshot('immediate', event=event)
                event.update(immediate_witness=witness, immediate_at=stamp,
                             immediate_paint_ms=(painted - before) * 1000)
                case.app.processEvents()
            wait_until(case.app, lambda: callback_errors or not w.prep_controller.admission_pending
                and not fixture.metadata.admission_pending and not getattr(w._state_committer, 'pending', False), seconds=120)
            if callback_errors:raise callback_errors[0]
            if w.prep_controller.admission_error:raise ValueError(w.prep_controller.admission_error)
            for event in events:
                if event['kind'] == 'metadata':
                    if 'durable_at' not in event:raise ValueError('Metadata intention lacks its exact joined canonical callback')
                    event['prepared_at'] = event['immediate_at']
                    event['prepared_paint_at'] = event['dispatched_at'] + event['immediate_paint_ms'] / 1000
                event['prepared_feedback_ms'] = (event['prepared_at'] - event['dispatched_at']) * 1000
                event['complete_prepared_paint_ms'] = (event['prepared_paint_at'] - event['dispatched_at']) * 1000
                event['canonical_durable_ms'] = (event['durable_at'] - event['dispatched_at']) * 1000
            # Evidence serialization competes with real Qt work and is included
            # in heartbeat/CPU. Its final drain is disclosed, never subtracted.
            wait_until(case.app, lambda: writer.error is not None or writer.pending == 0, seconds=120)
            if writer.error is not None:raise RuntimeError('Evidence writer failed') from writer.error
        heartbeat_result = heartbeat.stop()
        timed_ms = (time.perf_counter() - started) * 1000
        cpu_ms = (time.process_time() - cpu) * 1000
        memory = memory_sample(w, iteration)
        final = read_private_state(case.repository)
        seeds = {}
        for event in events:
            tid = event['track']
            if tid not in seeds and event['kind'] != 'metadata':
                seeds[tid] = seed_job(w.lib.tracks_by_id[tid], source=w.lib.source,
                    library_id=w.lib.source_library_id, job_id=event['job_id'], epoch=fixture.epochs[tid],
                    rows=case.rows, kind=event['kind'])
        replay_at = time.perf_counter()
        proof = replay_cycle(original, events, timeline, writer, seeds, case.rows, final,
                             fixture.metadata, w.lib.tracks_by_id, w.lib.source_metadata_catalogs)
        writer.retire([row['witness'] for row in captures])
        proof['private_witnesses_retired'] = True
        return dict(iteration=iteration, phase='first_use' if iteration == 0 else 'repeat', events=events,
                    heartbeat=heartbeat_result, capture_overhead=captures, timed_ms=timed_ms,
                    cpu_ms=cpu_ms, memory=memory,
                    oracle_replay_ms=(time.perf_counter() - replay_at) * 1000, proof=proof,
                    native_sql_performed=False, native_writes=len(case.native.applied))
    except Exception as error:
        return dict(iteration=iteration, phase='first_use' if iteration == 0 else 'repeat', events=events,
                    heartbeat=heartbeat.stop(), capture_overhead=captures,
                    timed_ms=(time.perf_counter() - started) * 1000,
                    cpu_ms=(time.process_time() - cpu) * 1000, memory=memory_sample(w, iteration),
                    error=dict(type=type(error).__name__, message=str(error)),
                    proof=dict(exact_final_prep=False, exact_final_metadata=False),
                    native_sql_performed=False, native_writes=len(case.native.applied))
    finally:
        heartbeat.timer.stop()
        lane.gesture_prepared.disconnect(prepared);lane.gesture_durable.disconnect(durable)


def summarize(cycles, runs, writer_receipt):
    if len(cycles) != runs + 1:raise ValueError('Missing first use or repeat cycle')
    repeated = cycles[1:]
    metrics = ('request_return_ms', 'complete_prepared_paint_ms', 'canonical_durable_ms')
    summaries = {metric: distribution([event[metric] for cycle in repeated for event in cycle['events']]) for metric in metrics}
    gaps = [gap for cycle in cycles for gap in cycle['heartbeat']['samples_ms']]
    violations = []
    for metric, target in (('request_return_ms', TARGETS['handler_p95_ms']),
                           ('complete_prepared_paint_ms', TARGETS['complete_prepared_paint_p95_ms'])):
        if summaries[metric]['p95_ms'] > target:violations.append(dict(metric=metric, observed_ms=summaries[metric]['p95_ms'], target_ms=target))
    if max(gaps) > TARGETS['max_event_gap_ms']:
        violations.append(dict(metric='max_event_gap_ms', observed_ms=max(gaps), target_ms=TARGETS['max_event_gap_ms']))
    bounded = (not writer_receipt['backpressure'] and writer_receipt['pending'] == 0 and writer_receipt['joined']
               and writer_receipt['peak_pending'] <= writer_receipt['capacity'] + 2)
    return dict(metrics=summaries, max_event_gap_ms=max(gaps), qualified_repetitions=runs >= 30,
                evidence_queue_bounded=bounded, targets_met=not violations and bounded,
                qualified=runs >= 30 and not violations and bounded, violations=violations)


def run_scenario(scenario, runs, root, *, seed=193, capacity=8):
    fixture = Fixture(scenario)
    writer = EvidenceWriter(Path(root) / scenario, capacity)
    source = fixture.case.source.read_bytes()
    try:
        cycles = []
        for iteration in range(runs + 1):
            cycle = run_cycle(fixture, scenario, iteration, writer, seed=seed)
            cycles.append(cycle)
            if cycle.get('error'):break
        writer.close()
        receipt = writer.receipt()
        return dict(scenario=scenario, grid_rows=GRID_ROWS, duration_seconds=7200,
                    cycles=cycles, evidence_writer=receipt,
                    summary=summarize(cycles, runs, receipt) if not cycles[-1].get('error') else None,
                    error=cycles[-1].get('error'),
                    source_sentinel_unchanged=fixture.case.source.read_bytes() == source,
                    limits=['Actual MainWindow generated fixture with inert decoder and source writer held.',
                            'Complete Qt grab is a fixture paint proxy; no physical input or pixel/audio latency.',
                            'All complete immutable witnesses stream to private temporary JSON; replay follows timing.',
                            'Evidence capture, serialization competition and backpressure stay in heartbeat measurements.',
                            'Metadata durability uses its exact joined local canonical callback; source SQL/ACK is not measured.',
                            'Fixture denies helper launch; memory lists exact owned helpers if any remain available.',
                            'Cue/grid timing uses window controls with a pinned inert position; absent-cue no-op uses the controller because the panel refuses absent deletes.'])
    finally:
        try:writer.close()
        finally:fixture.close()


def run_failure_cases():
    """Separate first-edit ownership refusals, never mixed into success p95."""
    from scripts.benchmark_edit_pipeline import Heartbeat, wait_until
    from soundbox.state_io import StateChangedError
    results = []
    for kind in ('source_session_aba', 'loaded_audio_epoch_changed', 'preparation_launch_error'):
        fixture = Fixture('empty_grid')
        fixture.reset()
        w = fixture.window;lane = w.prep_controller.state_lane
        baseline = read_private_state(fixture.case.repository)
        path = w.lib.tracks_by_id['7'].path
        audio = path.read_bytes()
        entered, release = threading.Event(), threading.Event()
        original = None
        heartbeat = Heartbeat()
        try:
            if kind == 'loaded_audio_epoch_changed':path.write_bytes(audio + b' changed generated epoch')
            def held(*args, **kwargs):
                entered.set()
                if not release.wait(10):raise RuntimeError('Generated ownership hold did not release')
                return original(*args, **kwargs)
            target = 'desktop.workers.OneShotTask.start' if kind == 'preparation_launch_error' else 'desktop.prep_state.edits.operation'
            if kind == 'preparation_launch_error':
                patch = mock.patch(target, side_effect=OSError('Generated preparation launch error'))
            elif kind == 'source_session_aba':
                from soundbox import prep_edits
                original = prep_edits.operation
                patch = mock.patch(target, side_effect=held)
            else:
                from contextlib import nullcontext
                patch = nullcontext()
            heartbeat.start();at = time.perf_counter()
            with patch:
                accepted = w._edit_grid('shift', 1, track_id='7')
                returned = time.perf_counter()
                identity = lane.queue[0]['gesture'].operation_id
                painted = not w.grab().isNull()
                if kind == 'source_session_aba':
                    wait_until(fixture.case.app, entered.is_set)
                    library = w.lib
                    w.lib = replace(library, source_library_id='generated-departed-source')
                    w._prep_source_occurrence()
                    w.lib = library;w._prep_source_occurrence()
                    release.set()
                wait_until(fixture.case.app, lambda: bool(w.prep_controller.admission_error), seconds=30)
                wait_until(fixture.case.app, lambda: lane._bulk_owner.pending == 0)
            elapsed = (time.perf_counter() - at) * 1000
            gaps = heartbeat.stop()
            error = lane.failed[0][1]
            evidence = dict(case=kind, accepted=accepted is True, request_return_ms=(returned - at) * 1000,
                failed_after_ms=elapsed, heartbeat=gaps, painted_proxy=painted,
                operation_id=identity, retained_operation_id=lane.failed[0][0]['gesture'].operation_id,
                error_type=type(error).__name__, expected_error=isinstance(error, OSError if kind == 'preparation_launch_error' else StateChangedError),
                exact_canonical_unchanged=same_json(read_private_state(fixture.case.repository), baseline),
                source_token_released=not w.tag_controller.state_commit_owned and not w._state_publication,
                workers_joined=lane._bulk_owner.pending == 0, native_writes=len(fixture.case.native.applied),
                memory=memory_sample(w, 0), repetitions=1,
                scope='Separate injected ownership/launch failure; timing diagnostic, excluded from success distributions')
            if (not evidence['accepted'] or not evidence['expected_error'] or not evidence['exact_canonical_unchanged']
                    or not evidence['source_token_released'] or not evidence['workers_joined']
                    or evidence['operation_id'] != evidence['retained_operation_id'] or evidence['native_writes']):
                raise ValueError('Generated failure did not retain its exact intention and release ownership')
            results.append(evidence)
        finally:
            release.set();heartbeat.timer.stop();path.write_bytes(audio);fixture.close()
    return results


def validate_report(report):
    if report.get('schema') != 1 or report.get('scope') != 'bounded-heap-prep-fixture':
        raise ValueError('Unknown prep responsiveness receipt')
    for key in ('source_sha256', 'probe_sha256'):
        value = report.get(key)
        if type(value) is not str or len(value) != 64 or any(char not in '0123456789abcdef' for char in value):
            raise ValueError('Missing exact source/probe fingerprint')
    if report.get('source_sha256_after') != report['source_sha256']:
        raise ValueError('Source changed during measurement')
    runs = report.get('runs')
    if type(runs) is not int or runs < 1 or not report.get('workloads'):
        raise ValueError('Missing repeated prep observations')
    for workload in report['workloads']:
        if (workload.get('scenario') not in SCENARIOS or workload.get('grid_rows') != GRID_ROWS
                or workload.get('duration_seconds') != 7200 or not workload.get('source_sentinel_unchanged')
                or workload.get('error')):
            raise ValueError('Incomplete two-hour source-preserving fixture scope')
        cycles = workload['cycles'];receipt = workload['evidence_writer']
        count = len(action_plan(workload['scenario']))
        seen = set()
        for index, cycle in enumerate(cycles):
            if (cycle.get('iteration') != index or cycle.get('phase') != ('first_use' if index == 0 else 'repeat')
                    or len(cycle.get('events', [])) != count or cycle.get('native_writes') != 0
                    or not cycle.get('proof', {}).get('exact_final_prep')
                    or not cycle['proof'].get('exact_final_metadata')):
                raise ValueError('Missing complete first/repeated control or canonical proof')
            distribution(cycle['heartbeat']['samples_ms']);distribution([cycle['cpu_ms'], cycle['timed_ms']])
            if cycle['memory']['aggregate_rss_bytes'] != cycle['memory']['rss_bytes'] + sum(
                    helper['rss_bytes'] for helper in cycle['memory']['helpers'].values()):
                raise ValueError('Memory sample omits an owned helper')
            for event in cycle['events']:
                if event.get('accepted') is not True:raise ValueError('Success workload contains a refused control')
                for metric in ('request_return_ms', 'prepared_feedback_ms', 'complete_prepared_paint_ms', 'canonical_durable_ms'):
                    distribution([event.get(metric)])
                if event['canonical_durable_ms'] < event['prepared_feedback_ms']:
                    raise ValueError('Durability precedes complete preparation')
                for key in ('immediate_witness', 'prepared_witness'):
                    value = event.get(key)
                    if value is not None:
                        if value in seen:raise ValueError('A full witness was reused for another event')
                        seen.add(value)
        if workload.get('summary') != summarize(cycles, runs, receipt):
            raise ValueError('Summary differs from retained slow/raw observations')
        if (not receipt.get('joined') or receipt.get('pending') != 0
                or len(receipt.get('records', [])) != sum(len(cycle['capture_overhead']) for cycle in cycles)):
            raise ValueError('Missing joined complete evidence serialization')
        recorded = {row['identity'] for row in receipt['records']}
        if not seen.issubset(recorded):raise ValueError('An accepted event lost its complete full-value witness')
        if receipt.get('current_spool_bytes', 0) != 0:
            raise ValueError('Completed private evidence was not retired after independent replay')
    failures = report.get('failure_cases')
    if type(failures) is not list or {row.get('case') for row in failures} != {
            'source_session_aba', 'loaded_audio_epoch_changed', 'preparation_launch_error'}:
        raise ValueError('Missing separate first-edit failure coverage')
    for row in failures:
        if (not row.get('expected_error') or not row.get('exact_canonical_unchanged')
                or not row.get('source_token_released') or not row.get('workers_joined')
                or row.get('operation_id') != row.get('retained_operation_id') or row.get('native_writes') != 0):
            raise ValueError('A first-edit failure lost ownership or an original intention')


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--runs', type=int, default=30)
    parser.add_argument('--scenarios', choices=SCENARIOS, nargs='+', default=list(SCENARIOS))
    parser.add_argument('--seed', type=int, default=193)
    parser.add_argument('--evidence-capacity', type=int, default=8)
    parser.add_argument('--platform', choices=('cocoa', 'offscreen'), default='cocoa')
    args = parser.parse_args(argv)
    if not 1 <= args.runs <= 1000 or not 1 <= args.evidence_capacity <= 64:
        parser.error('Use1..1000 repetitions and1..64 evidence slots')
    if len(set(args.scenarios)) != len(args.scenarios):parser.error('Scenario selection must be unique')
    return args


def main(argv=None):
    args = arguments(argv)
    os.environ['QT_QPA_PLATFORM'] = args.platform
    from scripts.build_composition import source_fingerprint
    from desktop.native_deck import native_library_path
    from PySide6.QtCore import qVersion
    before = source_fingerprint()
    native = native_library_path()
    report = dict(schema=1, scope='bounded-heap-prep-fixture', runs=args.runs, platform=args.platform,
                  source_sha256=before, probe_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  native_library_sha256=hashlib.sha256(native.read_bytes()).hexdigest() if native else None,
                  python=sys.version, qt=qVersion(), machine=platform.machine(), targets=TARGETS, workloads=[])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='soundbox-prep-evidence-') as temporary:
            for scenario in args.scenarios:
                report['workloads'].append(run_scenario(scenario, args.runs, Path(temporary),
                    seed=args.seed, capacity=args.evidence_capacity))
                if report['workloads'][-1].get('error'):
                    raise ValueError('Incomplete prep workload: ' + repr(report['workloads'][-1]['error']))
                print(scenario + ': complete', flush=True)
            report['failure_cases'] = run_failure_cases()
    finally:
        report['source_sha256_after'] = source_fingerprint()
        args.out.write_bytes(json.dumps(report, indent=2, allow_nan=False).encode() + b'\n')
    validate_report(report)
    print('Report:', args.out)


if __name__ == '__main__':
    main()

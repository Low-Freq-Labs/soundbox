"""Explicit isolated current-tree prep benchmark; never a release acceptance gate.

Run a single reviewed case: PYTHONPATH=. .venv/bin/python research/prep_grid_baseline.py --case tiny
Cases 8/16 require independent review before execution; stress requires a second
memory review. No native deck, playback, source SQL, permission or live app is used.
Timing and structural-counter passes run separately and must give equal outcomes.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import fcntl
import inspect
import json
import os
from pathlib import Path
import queue
import signal
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from unittest import mock
from uuid import UUID

import psutil

PREFIX = 'PREP_BASELINE '
RSS_LIMIT = 1280 * 1024**2
CASE_SECONDS = 120
GESTURE_SECONDS = 30


def emit(value):
    print(PREFIX + json.dumps(value, sort_keys=True), flush=True)


def recipe(case):
    if case == 'tiny':
        return dict(jobs=2, rows=64, bpm=128, duration=31, timing_trials=1)
    if case in ('8', '16'):
        return dict(jobs=int(case), rows=15360, bpm=128, duration=7200, timing_trials=4)
    return dict(jobs=2, rows=400000, bpm=600, duration=40000, timing_trials=1)


def parent(case):
    """Own one child; never signal a group after its leader has been reaped."""
    directory = tempfile.mkdtemp(prefix='soundbox-prep-baseline-')
    retain_directory = False
    process = None
    try:
        command = [sys.executable, str(Path(__file__).absolute()), '--case', case, '--child', directory]
        environment = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONDONTWRITEBYTECODE='1',
            PYTHONPATH=str(Path(__file__).absolute().parents[1]))
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, env=environment, start_new_session=True)
        created = psutil.Process(process.pid).create_time()
        session_id = os.getsid(process.pid)
        group_id = os.getpgid(process.pid)
        assert session_id == process.pid == group_id
        output = queue.Queue()
        diagnostic = []
        tracked_descendants = {}
        signals_sent = []

        def receive():
            for line in process.stdout:
                output.put(line.rstrip())

        def signal_owned(sig):
            # This thread is the only reaper. Once poll returns None, a child
            # exiting before kill remains an unreaped zombie: its PID/PGID
            # cannot be recycled between this check and the signal.
            if process.poll() is not None:
                return False
            try:
                owner = psutil.Process(process.pid)
                if (owner.create_time() != created or os.getsid(process.pid) != session_id
                        or os.getpgid(process.pid) != group_id):
                    diagnostic.append('Child/session identity uncertain; no signal sent')
                    return False
                os.killpg(group_id, sig)
                signals_sent.append(signal.Signals(sig).name)
                return True
            except (ProcessLookupError, psutil.NoSuchProcess):
                return False

        reader = threading.Thread(target=receive, daemon=True)
        reader.start()
        start = time.monotonic()
        gesture_start = None
        peak = 0
        events = []
        abort = None
        try:
            while process.poll() is None or not output.empty() or reader.is_alive():
                while not output.empty():
                    line = output.get_nowait()
                    if line.startswith(PREFIX):
                        event = json.loads(line[len(PREFIX):])
                        events.append(event)
                        if event.get('event') == 'gesture_begin':
                            gesture_start = time.monotonic()
                        if event.get('event') == 'gesture_end':
                            gesture_start = None
                    else:
                        diagnostic.append(line)
                        diagnostic = diagnostic[-80:]
                if time.monotonic() - start > CASE_SECONDS:
                    abort = 'Child/owned-output wall budget exceeded'
                    break
                if process.poll() is None:
                    try:
                        owned = psutil.Process(process.pid)
                        descendants = owned.children(recursive=True)
                        for item in descendants:
                            tracked_descendants[item.pid] = item.create_time()
                        rss = sum(item.memory_info().rss for item in (owned, *descendants))
                        peak = max(peak, rss)
                    except psutil.NoSuchProcess:
                        pass
                    now = time.monotonic()
                    if peak > RSS_LIMIT:
                        abort = 'RSS budget exceeded'
                    elif gesture_start is not None and now - gesture_start > GESTURE_SECONDS:
                        abort = 'Gesture wall budget exceeded'
                    if abort:
                        break
                time.sleep(.02)
        finally:
            if process.poll() is None:
                signal_owned(signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                signal_owned(signal.SIGKILL)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    retain_directory = True
                    abort = 'Child ownership/termination uncertain; generated root retained'
            reader.join(timeout=2)
        remaining = []
        for pid, identity in tracked_descendants.items():
            try:
                descendant = psutil.Process(pid)
                if descendant.create_time() == identity:
                    remaining.append(pid)
            except psutil.NoSuchProcess:
                pass
        if remaining:
            retain_directory = True
            abort = 'Descendants remain after child exit; no uncertain group signal sent'
        result = dict(case=case, events=events, peak_owned_rss_bytes=peak,
            child_exit=process.returncode, abort=abort, diagnostics=diagnostic,
            signals_sent=signals_sent, remaining_descendants=remaining,
            retained_root=directory if retain_directory else None,
            native_upload='unmeasured: inert backend; no CoreAudio/Metal construction')
        emit(result)
        completed = any(event.get('event') == 'completed' and event.get('equal_outcomes') is True for event in events)
        return 0 if process.returncode == 0 and abort is None and completed else 1
    finally:
        if process is not None and process.poll() is None:
            retain_directory = True
        if not retain_directory:
            shutil.rmtree(directory)


class StructuralCounters:
    """Count actual Python row-loop bodies/copy dispatch and exact JSON bytes.

    The explicitly named Python loops are a lower bound, not a complete count
    of C encoder iterations. JSON bytes and grid rows submitted to hash/encode
    are reported separately. Instrumented timings are never speed evidence.
    """
    def __init__(self):
        self.main = threading.get_ident()
        self.counts = defaultdict(int)
        self.lines = {}
        self.thread_buckets = {self.main: 'gui_python_row_loop_bodies'}
        self.active = False

    def add(self, name, count=1):
        if self.active:
            prefix = 'gui_' if threading.get_ident() == self.main else 'worker_'
            self.counts[prefix + name] += count

    @staticmethod
    def beat_row(value):
        return (isinstance(value, list) and len(value) == 3 and type(value[0]) is int
                and value[0] in (1, 2, 3, 4) and type(value[1]) is int
                and type(value[2]) in (int, float))

    def line_event(self, code, line):
        # Only these three code objects generate events. Disable every other
        # line site after its first event; no global call/frame tracing runs.
        if line != self.lines[code]:
            return sys.monitoring.DISABLE
        if self.active:
            identity = threading.get_ident()
            key = self.thread_buckets.get(identity)
            if key is None:
                key = 'worker_python_row_loop_bodies'
                self.thread_buckets[identity] = key
            self.counts[key] += 1
        return None

    def install(self, stack, prep, grid, waveform):
        import copy
        for function, marker in ((prep.validate, 'if (not isinstance(row, list)'),
                                 (grid._validated, 'if (not isinstance(beat, Beat)'),
                                 (waveform.set_grid, 'if len(row) < 2:')):
            lines, first = inspect.getsourcelines(function)
            self.lines[function.__code__] = first + next(i for i, line in enumerate(lines) if marker in line)
        original_copy = copy._deepcopy_dispatch[list]
        original_dumps = json.dumps
        original_loads = json.loads
        original_digest = prep.digest

        def copy_list(value, memo, *args):
            if self.beat_row(value):
                self.add('beat_row_deepcopies')
            return original_copy(value, memo, *args)

        def dumps(value, *args, **kwargs):
            result = original_dumps(value, *args, **kwargs)
            self.add('json_encoded_bytes', len(result.encode()))
            return result

        def loads(value, *args, **kwargs):
            self.add('json_decoded_bytes', len(value.encode() if isinstance(value, str) else value))
            return original_loads(value, *args, **kwargs)

        def digest(value):
            if isinstance(value, list) and value and self.beat_row(value[0]):
                self.add('grid_rows_hashed', len(value))
            return original_digest(value)

        stack.enter_context(mock.patch.dict(copy._deepcopy_dispatch, {list: copy_list}))
        stack.enter_context(mock.patch.object(json, 'dumps', dumps))
        stack.enter_context(mock.patch.object(json, 'loads', loads))
        stack.enter_context(mock.patch.object(prep, 'digest', digest))
        monitoring = getattr(sys, 'monitoring', None)
        if monitoring is None:
            raise RuntimeError('This counter requires reviewed Python 3.14 per-code monitoring')
        available = [identity for identity in (3, 4) if monitoring.get_tool(identity) is None]
        if not available:
            raise RuntimeError('No monitoring tool slot is available; no tracing fallback is authorized')
        tool_id = available[0]
        monitoring.use_tool_id(tool_id, 'soundbox-prep-grid-baseline')
        stack.callback(monitoring.free_tool_id, tool_id)
        monitoring.register_callback(tool_id, monitoring.events.LINE, self.line_event)
        stack.callback(monitoring.register_callback, tool_id, monitoring.events.LINE, None)
        for code in self.lines:
            monitoring.set_local_events(tool_id, code, monitoring.events.LINE)
            stack.callback(monitoring.set_local_events, tool_id, code, 0)



def child(case, directory):
    from PySide6.QtCore import QStandardPaths, QThread, QTimer
    from PySide6.QtWidgets import QApplication
    from desktop.app import MainWindow
    from desktop.model import TrackModel
    from desktop.native_deck import UnavailableDeckBackend
    from desktop.player import WaveformBar
    from soundbox import analysis, prep_edits as prep, rekordbox_db
    from soundbox import rekordbox_grid as grid
    from soundbox.library import Library, Track
    from soundbox.providers import Providers
    from soundbox.rekordbox_cue_store import _encode_row
    from soundbox.state_io import atomic_bytes
    from soundbox.state_repository import StateRepository, read_state
    from tests import test_rekordbox_cues as cue_fixture
    from tests import test_rekordbox_grid as grid_fixture

    root = Path(directory).resolve()
    source = root / 'master.db'
    source.write_bytes(b'Generated source identity sentinel; never SQL or decoded audio')
    spec = recipe(case)
    setup_started = time.perf_counter()
    QStandardPaths.setTestModeEnabled(True)
    app = QApplication.instance() or QApplication([])
    originals = {}
    events = []
    last_durable = {}
    window = None
    metrics = StructuralCounters()

    def forbidden(*_args, **_kwargs):
        raise AssertionError('Baseline attempted real source/device/app/network/SQL discovery')

    def confined_track(track):
        assert str(track.path) in originals, 'Generated protocol received another audio path'

    def state_signature(queue_value):
        return {job['track_id']: dict(id=job['id'], operations=tuple(op['id'] for op in job['operations']),
            prepared=deepcopy(job['prepared']), error=job['error']) for job in queue_value}

    def mark(event, **values):
        events.append(dict(event=event, at=time.perf_counter(), **values))

    audit_active = [False]

    def mutation_path(path, directory_fd=None):
        candidate = Path(os.fsdecode(path))
        if candidate.is_absolute():
            return candidate.resolve(strict=False)
        if directory_fd is None or directory_fd == -1:
            return Path(os.path.abspath(candidate)).resolve(strict=False)
        if hasattr(fcntl, 'F_GETPATH'):
            raw = fcntl.fcntl(directory_fd, fcntl.F_GETPATH, bytes(1024))
            parent = Path(os.fsdecode(raw.split(b'\0', 1)[0]))
        else:
            parent = Path(os.readlink('/proc/self/fd/' + str(directory_fd)))
        resolved = parent.resolve(strict=True)
        opened = os.fstat(directory_fd)
        named = resolved.stat()
        if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
            raise AssertionError('Generated directory descriptor no longer names its observed parent')
        return (resolved / candidate).resolve(strict=False)

    def filesystem_guard(event, arguments):
        if not audit_active[0]:
            return
        if event == 'open':
            path, mode, flags = arguments
            if not isinstance(path, (str, bytes, os.PathLike)):
                return
            absolute = Path(os.path.abspath(os.fsdecode(path)))
            resolved = absolute.resolve(strict=False)
            writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if writing and (not Path(os.fsdecode(path)).is_absolute() or not resolved.is_relative_to(root)):
                raise AssertionError('Baseline attempted a write outside its owned TEMP root')
            if absolute.suffix in ('.db', '.db-wal', '.db-shm') and not resolved.is_relative_to(root):
                raise AssertionError('Baseline attempted an external source database read')
        elif event in ('os.mkdir', 'os.remove', 'os.rmdir', 'os.rename'):
            if event == 'os.rename':
                observed = ((arguments[0], arguments[2]), (arguments[1], arguments[3]))
            elif event == 'os.mkdir':
                observed = ((arguments[0], arguments[2]),)
            else:
                observed = ((arguments[0], arguments[1]),)
            for path, directory_fd in observed:
                if not mutation_path(path, directory_fd).is_relative_to(root):
                    raise AssertionError('Baseline attempted redirected/outside-TEMP filesystem mutation')


    sys.addaudithook(filesystem_guard)
    with ExitStack() as isolation:
        audit_active[0] = True
        isolation.callback(lambda: audit_active.__setitem__(0, False))
        # Construction schedules refresh; suppress only its scheduling-facing
        # hook while concrete discovery/read/SQL/helper entrypoints refuse.
        isolation.enter_context(mock.patch.object(MainWindow, '_refresh_devices', lambda *_: None))
        for target in ('soundbox.rekordbox_db.db_available',):
            isolation.enter_context(mock.patch(target, return_value=False))
        for target in ('soundbox.rekordbox_db.load_live', 'sqlite3.connect', 'socket.create_connection',
                       'psutil.process_iter', 'desktop.grid_controller.PilotGridStore',
                       'subprocess.Popen', 'subprocess.run', 'socket.socket',
                       'soundbox.native_cipher.key_connection', 'soundbox.mac_process.rekordbox_running',
                       'desktop.app.DeviceScanWorker'):
            isolation.enter_context(mock.patch(target, side_effect=forbidden))
        isolation.enter_context(mock.patch('desktop.player.NativeDeckBackend',
            side_effect=lambda _wave, parent: UnavailableDeckBackend('Generated inert benchmark', parent)))
        isolation.enter_context(mock.patch('desktop.prep_controller.assert_rekordbox_closed', return_value=None))
        isolation.enter_context(mock.patch('desktop.prep_controller.validate_track_path', side_effect=confined_track))
        construction_started = time.perf_counter()
        window = MainWindow(providers=Providers('public'), isolated_dir=root / 'app',
            initial_state={'settings': {'rekordbox_db_path': str(source)}})
        construction_ms = (time.perf_counter() - construction_started) * 1000
        try:
            rows = [[i % 4 + 1, 39 + round(i * 60000 / spec['bpm']), float(spec['bpm'])]
                    for i in range(spec['rows'])]
            assert rows[-1][1] < spec['duration'] * 1000
            initial_beats = tuple(grid.Beat(row[0], round(row[2] * 100), row[1]) for row in rows)
            original_dat = grid_fixture.primary(initial_beats)
            # Full native duration witness: complete generated 150Hz detail.
            samples = spec['duration'] * 150
            original_ext = grid_fixture.container(
                grid_fixture.section(b'PQT2', bytes.fromhex('000000000100000200000000') + bytes(32), 56),
                grid_fixture.section(b'PWV3', struct.pack('>III', 1, samples, 0x960000) + bytes(samples), 24))
            cue_state = cue_fixture.snapshot()
            cue_state.track.update(Analysed=105, BPM=spec['bpm'] * 100, TrackInfoUpdated='6',
                AnalysisUpdated='2', Length=spec['duration'],
                AnalysisDataPath='/PIONEER/USBANLZ/generated/ANLZ0000.DAT')
            jobs = []
            tracks = {}
            records = {}
            for index in range(spec['jobs']):
                tid = str(7 + index)
                audio = root / ('generated-' + tid + '.wav')
                audio.write_bytes(('Generated audio sentinel ' + tid).encode())
                originals[str(audio)] = audio.read_bytes()
                raw_row = dict(cue_state.track, ID=tid, FolderPath=str(audio),
                    UUID=str(UUID(int=1000 + index)))
                snapshot = replace(cue_state, track=raw_row)
                track = Track(tid, 'Generated two-hour set ' + tid, '', audio.as_uri(),
                    bpm=str(spec['bpm']), source_native_id=tid, source_uuid=raw_row['UUID'],
                    source_analysis_path=str(root / 'generated-analysis'),
                    **rekordbox_db.cue_snapshot_fields(snapshot))
                tracks[tid] = track
                captured_rows = rows if index == 0 or case != 'stress' else rows[:64]
                record = dict(engine=analysis.ENGINE, path=str(audio), epoch=analysis.identity(audio.stat()),
                    size=audio.stat().st_size, sha256=hashlib.sha256(originals[str(audio)]).hexdigest(),
                    duration=spec['duration'], bpm=spec['bpm'], key='8A', first_cue=None,
                    beats=deepcopy(captured_rows))
                analysis.validate_result(record)
                records[analysis.result_key(audio)] = record
                job = dict(version=2, id=str(UUID(int=2000 + index)), track_id=tid,
                    path=str(audio), source=str(source), library_id='generated-grid-library',
                    epoch=record['epoch'], sha256=record['sha256'], duration=spec['duration'], native_ready=True,
                    grid=deepcopy(captured_rows), cues=[], operations=[], prepared=None, error='',
                    native_id=tid, source_uuid=raw_row['UUID'], native_path=str(audio))
                with mock.patch.object(prep, 'uuid4', return_value=UUID(int=3000 + index)):
                    job = prep.operation(job, 'grid', 'shift', 1)
                if index:
                    job['error'] = 'Generated retained backlog; no source dispatch'
                jobs.append(job)
            prep.validate(jobs)
            selected = tracks['7']
            cue_state = replace(cue_state, track=dict(cue_state.track, ID='7', UUID=selected.source_uuid,
                                                       FolderPath=str(selected.path)))
            library = Library(tracks, [], source, source_kind='rekordbox-db',
                              source_library_id='generated-grid-library')
            window.lib = library
            window.tag_controller.configure(library, False)
            window.tag_controller.verified = True
            window.tag_controller._recover_pending = lambda *_: None
            window.grid_controller._requires_authority = False
            window.tag_controller._requires_cue_authority = False
            window._rekordbox_source_verified = False
            window.model = TrackModel([window._row_for(track) for track in tracks.values()])
            pb = window.player_bar
            pb._track_id = '7'
            pb._src_path = str(selected.path)
            pb._dur = spec['duration'] * 1000
            pb._native_error = ''
            pb._pending_autoplay = False
            pb.cue_panel._loaded = True
            pb._analysis_parts = dict(beats=deepcopy(jobs[0]['grid']), provenance={'grid': 'rekordbox'})
            pb._bpm = spec['bpm']
            prep_controller = window.prep_controller
            prep_controller.timer.stop()
            state = dict(dat=original_dat, ext=original_ext, cues=cue_state,
                counter=dict(registry_id='localUpdateCount', int_1=41, updated_at='keep'))
            state['file'] = grid_fixture.content_file(cue_state.track, original_dat)
            applied = []

            class GeneratedStore:
                def snapshot(self):
                    return grid.GridSnapshot(deepcopy(state['cues'].track), state['dat'], state['ext'], deepcopy(state['file']))

                def cue_snapshot(self):
                    return deepcopy(state['cues'])

                def apply(self, request):
                    durable = last_durable['7']
                    assert durable['prepared']['request'] == json.loads(json.dumps(asdict(request)))
                    mark('generated_source_apply', operation_id=durable['prepared']['operation_id'])
                    delta = grid.plan_grid_edit(self.snapshot(), state['counter'], request, timestamp=cue_fixture.STAMP)
                    state['dat'], state['ext'] = delta.dat, delta.ext
                    if delta.changes:
                        state['cues'] = replace(state['cues'], track=delta.changes[0].after)
                        state['counter'] = delta.changes[1].after
                        if len(delta.changes) > 2:
                            state['file'] = delta.changes[2].after
                    snap = self.snapshot()
                    receipt = dict(format='soundbox-native-grid-v1', source=str(source),
                        library_id=library.source_library_id, track_id=selected.native_id,
                        source_file_id=[source.stat().st_dev, source.stat().st_ino], request=asdict(request),
                        outcome='committed', track_after=_encode_row(snap.track),
                        content_file_after=_encode_row(snap.content_file),
                        files={role: dict(after=hashlib.sha256(raw).hexdigest())
                               for role, raw in (('DAT', snap.dat), ('EXT', snap.ext))})
                    recovery = window.tag_controller._write_root(library)
                    recovery.mkdir(parents=True, exist_ok=True)
                    atomic_bytes(recovery / 'grid-completed.json', json.dumps(receipt).encode())
                    applied.append(durable['prepared']['operation_id'])

            store = GeneratedStore()
            window.grid_controller._factory = lambda *_: store
            patch_signatures = {}
            original_prepare = StateRepository.prepare_patch
            original_commit = StateRepository.commit_patch

            def prepare(repository, replacements, removals=()):
                patch = original_prepare(repository, replacements, removals)
                queue_value = replacements.get(('settings', prep.KEY))
                if queue_value is not None:
                    patch_signatures[id(patch)] = state_signature(queue_value)
                    metrics.add('prep_patch_encoded_bytes', len(patch._payload))
                return patch

            def commit(repository, patch, **kwargs):
                start_cpu = time.thread_time()
                result = original_commit(repository, patch, **kwargs)
                signature = patch_signatures.get(id(patch))
                if signature is not None:
                    last_durable.clear()
                    last_durable.update(signature)
                    mark('canonical_commit', signature=signature, worker_cpu_ms=(time.thread_time() - start_cpu) * 1000)
                return result

            isolation.enter_context(mock.patch.object(StateRepository, 'prepare_patch', prepare))
            isolation.enter_context(mock.patch.object(StateRepository, 'commit_patch', commit))
            original_run = window.tag_controller.run_prep_job

            def run_prep(work, completed):
                def measured_work():
                    started_wall = time.perf_counter()
                    started_cpu = time.thread_time()
                    try:
                        return work()
                    finally:
                        mark('prep_worker', wall_ms=(time.perf_counter() - started_wall) * 1000,
                             cpu_ms=(time.thread_time() - started_cpu) * 1000)
                return original_run(measured_work, completed)
            isolation.enter_context(mock.patch.object(window.tag_controller, 'run_prep_job', run_prep))

            def record_epochs():
                record_root = window._state_repository.path.parent / '.state-records'
                return {path.relative_to(record_root).as_posix():
                    (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    for path in record_root.rglob('*') if path.is_file()
                    for info in (path.stat(),)}

            emit(dict(event='fixture_ready', preparation_ms=(time.perf_counter() - setup_started) * 1000,
                window_construction_ms=construction_ms, physical_audio_bytes=sum(map(len, originals.values())),
                generated_dat_bytes=len(original_dat), generated_ext_bytes=len(original_ext),
                recipe=spec, source_sql='forbidden', authority='none', playback='forbidden',
                native_upload='unmeasured: inert backend'))
            previews = []
            original_refresh_grid = pb.refresh_live_grid

            def refresh_grid(track_id, path, beats, bpm):
                result = original_refresh_grid(track_id, path, beats, bpm)
                if track_id == '7' and str(path) == str(selected.path):
                    # Constant-cost retention: equality/hash checks belong after
                    # the timed route, never in this actual publication callback.
                    previews.append(dict(at=time.perf_counter(), rows=pb._analysis_parts['beats'],
                        wave_rows=pb.wave._beats, times=pb.wave._beat_times,
                        generation=pb._analysis_generation, native_result=result,
                        operations=last_durable.get('7', {}).get('operations'),
                        source_applies=len(applied)))
                return result
            isolation.enter_context(mock.patch.object(pb, 'refresh_live_grid', refresh_grid))
            if case == 'tiny':
                # Direct semantic calibration is outside every timed sample. A
                # refused row must still visit the actual first validation body.
                calibration = {}
                tools_before = tuple(sys.monitoring.get_tool(identity) for identity in (3, 4))
                with ExitStack() as counter_calibration:
                    metrics.install(counter_calibration, prep, grid, WaveformBar)
                    metrics.active = True
                    small_rows = [[1, 39, 128.0], [2, 508, 128.0], [3, 977, 128.0]]
                    small_job = {**jobs[0], 'grid': small_rows}

                    def calibrate(name, action, expected, *, refused=None):
                        before = metrics.counts['gui_python_row_loop_bodies']
                        if refused is None:
                            action()
                        else:
                            try:
                                action()
                            except refused:
                                pass
                            else:
                                raise AssertionError('Counter calibration did not refuse its malformed input')
                        count = metrics.counts['gui_python_row_loop_bodies'] - before
                        assert count == expected, (name, count, expected)
                        calibration[name] = count

                    calibrate('prep_valid', lambda: prep.validate([small_job]), 3)
                    calibrate('prep_refused', lambda: prep.validate([{**small_job, 'grid': [[0, 39, 128.0]]}]),
                        1, refused=ValueError)
                    small_beats = tuple(grid.Beat(row[0], 12800, row[1]) for row in small_rows)
                    calibrate('native_valid', lambda: grid._validated(small_beats), 3)
                    from soundbox.rekordbox_write import WriteProofError
                    calibrate('native_refused', lambda: grid._validated((grid.Beat(0, 12800, 39),)),
                        1, refused=WriteProofError)
                    probe_wave = WaveformBar()
                    try:
                        calibrate('wave_valid', lambda: probe_wave.set_grid(small_rows), 3)
                        calibrate('wave_skipped_short_row', lambda: probe_wave.set_grid([[]]), 1)
                        assert probe_wave._beat_times == []
                    finally:
                        probe_wave.close()
                        probe_wave.deleteLater()

                    class CalibrationThread(QThread):
                        error = None

                        def run(self):
                            try:
                                grid._validated(small_beats)
                            except Exception as error:
                                self.error = error

                    before_worker = metrics.counts['worker_python_row_loop_bodies']
                    worker = CalibrationThread()
                    worker.start()
                    assert worker.wait(5000), 'Counter calibration QThread did not join'
                    assert worker.error is None, worker.error
                    calibration['qthread_native_valid'] = metrics.counts['worker_python_row_loop_bodies'] - before_worker
                    assert calibration['qthread_native_valid'] == 3
                    worker.deleteLater()
                    metrics.active = False
                assert tuple(sys.monitoring.get_tool(identity) for identity in (3, 4)) == tools_before
                assert all(sys.monitoring.get_local_events(identity, code) == 0
                    for identity in (3, 4) if tools_before[identity - 3] is None for code in metrics.lines)
                metrics.counts.clear()
                emit(dict(event='counter_calibration', counts=calibration,
                    mechanism='sys.monitoring per-code LINE; GUI and actual QThread', tools_released=True))
            outcomes = []
            trials = [(False, index) for index in range(spec['timing_trials'])] + [(True, 0)]
            for structural, index in trials:
                prep_controller.timer.stop()
                prep_controller._native_owner_not_before = time.monotonic() + 3600
                state.update(dat=original_dat, ext=original_ext, cues=deepcopy(cue_state),
                    counter=dict(registry_id='localUpdateCount', int_1=41, updated_at='keep'),
                    file=grid_fixture.content_file(cue_state.track, original_dat))
                window.settings[prep.KEY] = deepcopy(jobs)
                window.settings['analysis_results'] = deepcopy(records)
                assert window._save_state(renew_presentation=False)
                records_before = record_epochs()
                prep_controller.errors.clear()
                window.grid_controller._stores.clear()
                pb._analysis_parts = dict(beats=deepcopy(jobs[0]['grid']), provenance={'grid': 'rekordbox'})
                pb._live_grid = None
                events.clear()
                applied.clear()
                previews.clear()
                expected_rows = prep.grid_edit(jobs[0]['grid'], 'shift', 1, spec['duration'], native=True)
                gaps = []
                previous_tick = [time.perf_counter()]
                timer = QTimer()
                timer.setInterval(5)

                def heartbeat():
                    now = time.perf_counter()
                    gaps.append((now - previous_tick[0]) * 1000)
                    previous_tick[0] = now
                timer.timeout.connect(heartbeat)
                timer.start()
                with ExitStack() as instrumentation:
                    if structural:
                        metrics.install(instrumentation, prep, grid, WaveformBar)
                    emit(dict(event='gesture_begin', structural=structural, trial=index))
                    metrics.active = structural
                    started = time.perf_counter()
                    accepted = window._edit_grid('shift', 1, track_id='7')
                    handler_ms = (time.perf_counter() - started) * 1000
                    assert accepted, prep_controller.errors
                    # Admission persists before the source pump is allowed to run.
                    while prep_controller.state_lane.pending:
                        assert time.perf_counter() - started < GESTURE_SECONDS
                        app.processEvents()
                        time.sleep(.001)
                    assert last_durable['7']['operations'][:1] == (jobs[0]['operations'][0]['id'],)
                    operation_ids = tuple(op['id'] for op in prep_controller.job('7')['operations'])
                    assert len(operation_ids) == 2
                    intent_event = next(event for event in events
                        if event['event'] == 'canonical_commit'
                        and event['signature'].get('7', {}).get('operations') == operation_ids
                        and event['signature']['7']['prepared'] is None)
                    assert previews, 'No actual Python waveform preview publication occurred'
                    first_preview = previews[0]
                    assert first_preview['operations'] == operation_ids
                    assert first_preview['source_applies'] == 0
                    assert first_preview['at'] >= intent_event['at']
                    intent_ms = (intent_event['at'] - started) * 1000
                    preview_ms = (first_preview['at'] - started) * 1000
                    prep_controller._native_owner_not_before = 0
                    prep_controller.pump()
                    while prep_controller.job('7') is not None or prep_controller.busy or prep_controller.state_lane.pending:
                        assert time.perf_counter() - started < GESTURE_SECONDS, prep_controller.errors
                        assert not prep_controller.errors, prep_controller.errors
                        app.processEvents()
                        time.sleep(.001)
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    metrics.active = False
                timer.stop()
                heartbeat()
                emit(dict(event='gesture_end', structural=structural, trial=index))
                assert first_preview['rows'] == expected_rows
                assert first_preview['wave_rows'] == expected_rows
                assert first_preview['times'] == [row[1] for row in expected_rows]
                assert first_preview['generation'] == pb._analysis_generation
                assert pb.wave._beat_times == [row[1] for row in expected_rows]
                native_rows = [[beat.number, beat.time_ms, beat.tempo / 100] for beat in grid.read_grid(state['dat'])]
                assert native_rows == expected_rows
                assert applied == list(operation_ids)
                saved = read_state(window._state_repository.path)
                assert saved['settings'][prep.KEY] == jobs[1:]
                assert window.settings[prep.KEY] == jobs[1:]
                assert pb._analysis_parts['beats'] == expected_rows
                for audio, payload in originals.items():
                    assert Path(audio).read_bytes() == payload
                records_after = record_epochs()
                record_changes = dict(
                    added=len(records_after.keys() - records_before.keys()),
                    removed=len(records_before.keys() - records_after.keys()),
                    retained_same_epoch=sum(records_before[name] == records_after[name]
                        for name in records_before.keys() & records_after.keys()),
                    replaced_epoch=sum(records_before[name] != records_after[name]
                        for name in records_before.keys() & records_after.keys()))
                outcome = dict(rows_sha256=prep.digest(native_rows),
                    retained_sha256=prep.digest(saved['settings'][prep.KEY]), source_counter=state['counter']['int_1'])
                # Operation IDs created by real gestures are private ephemeral
                # identity, preserved exactly through source apply and suffix ACK.
                outcomes.append(outcome)
                emit(dict(event='sample', structural=structural, trial=index,
                    handler_ms=handler_ms, durable_intent_ms=intent_ms, complete_preview_ms=preview_ms,
                    durable_suffix_ack_ms=elapsed_ms, max_gui_gap_ms=max(gaps),
                    p95_gui_gap_ms=sorted(gaps)[min(len(gaps) - 1, int(len(gaps) * .95))],
                    canonical_commits=len([event for event in events if event['event'] == 'canonical_commit']),
                    generated_source_applies=len(applied), operation_ids=list(operation_ids),
                    applied_operation_ids=list(applied), generated_prefix_id=jobs[0]['operations'][0]['id'],
                    gesture_operation_id=operation_ids[-1], outcome=outcome,
                    python_wave_preview=dict(rows=len(first_preview['rows']), times=len(first_preview['times']),
                        rows_sha256=prep.digest(first_preview['rows']), generation=first_preview['generation'],
                        native_upload='unmeasured: inert backend'),
                    prep_worker_wall_ms=sum(event['wall_ms'] for event in events if event['event'] == 'prep_worker'),
                    prep_worker_cpu_ms=sum(event['cpu_ms'] for event in events if event['event'] == 'prep_worker'),
                    canonical_worker_cpu_ms=sum(event['worker_cpu_ms'] for event in events if event['event'] == 'canonical_commit'),
                    record_epochs=record_changes,
                    counters=dict(metrics.counts) if structural else None))
            assert all(outcome == outcomes[0] for outcome in outcomes)
            assert all(not path.is_symlink() for path in root.rglob('*'))
            emit(dict(event='completed', recipe=spec, source='generated planners only',
                      native_upload='unmeasured: existing inert backend', equal_outcomes=True,
                      eof_scope='generated logical duration/PWV3 model only; real audio decoder/native writer unmeasured',
                      filesystem_scope='Python mutations resolve absolute paths or observed own dir_fd parents; relative open writes refuse because audit lacks dir_fd; not an OS sandbox/native-IO monitor',
                      counters_scope='sys.monitoring per-code LINE actual named row-loop bodies across GUI/QThread; list-copy dispatch and exact JSON bytes; C encoder row visits uncounted'))
        finally:
            metrics.active = False
            if window is not None:
                window.shutdown()
                window.close()
                window.deleteLater()
                app.processEvents()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('tiny', '8', '16', 'stress'), required=True)
    parser.add_argument('--child', help=argparse.SUPPRESS)
    args = parser.parse_args()
    return child(args.case, args.child) if args.child else parent(args.case)


if __name__ == '__main__':
    raise SystemExit(main())

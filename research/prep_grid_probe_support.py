"""Reviewed-baseline-derived mechanics for the explicit candidate probe.

Supervisor lifecycle is copied from prep_grid_baseline.parent with an explicit
entrypoint and candidate output prefix. Fixture assembly uses the same procedural
recipe and existing cue/grid builders. Nothing provisions source authority.
Importing this module does not construct Qt, fixtures, children or counters.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
import fcntl
import gc
import hashlib
import inspect
import json
import os
from pathlib import Path
import queue
import secrets
import stat
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from unittest import mock
from uuid import UUID

import psutil

from research.prep_grid_baseline import (
    CASE_SECONDS, GESTURE_SECONDS, RSS_LIMIT, StructuralCounters, recipe,
)

PREFIX = 'PREP_CANDIDATE '
SOURCE_SENTINEL = b'Generated source identity sentinel; never SQL or decoded audio'
BASELINE_SHA256 = 'd9be95a3ac7da64ee1aa62c1f98f7e5eb0f5b7f851504f3aaf2f6290efc365d2'


def emit(value):
    print(PREFIX + json.dumps(value, sort_keys=True), flush=True)


def root_facts(path):
    """No creation or mutation; pin one parent-owned generated root entry."""
    try:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path:
            return None
        return dict(path=str(path), dev=info.st_dev, ino=info.st_ino, uid=info.st_uid,
                    mode=stat.S_IMODE(info.st_mode))
    except OSError:
        return None


def validate_child_root(directory, token):
    """Reject arbitrary --child paths before Qt/fixture creation or any write.

    This is an invocation/custody check, not protection against root or a caller
    deliberately forging the entire private protocol/environment.
    """
    root = Path(directory)
    binding = json.loads(os.environ.pop('SOUNDBOX_PREP_CANDIDATE_CHILD', '{}'))
    assert set(binding) == {'root', 'nonce', 'parent_pid', 'parent_birth'}
    assert token and token == binding['nonce']
    assert root.is_absolute() and root.name.startswith('soundbox-prep-candidate-')
    assert root.parent == Path(tempfile.gettempdir()).resolve(strict=True)
    facts = root_facts(root)
    assert facts is not None and facts == binding['root']
    assert facts['uid'] == os.getuid() and facts['mode'] == 0o700
    assert binding['parent_pid'] == os.getppid()
    assert psutil.Process(os.getppid()).create_time() == binding['parent_birth']
    return root


def supervise(case, entrypoint, *, diagnostic=False):
    """Own one child; never signal a group after its leader has been reaped."""
    directory = tempfile.mkdtemp(prefix='soundbox-prep-candidate-',
        dir=str(Path(tempfile.gettempdir()).resolve(strict=True)))
    root_identity = root_facts(Path(directory))
    nonce = secrets.token_hex(24)
    binding = dict(root=root_identity, nonce=nonce, parent_pid=os.getpid(),
        parent_birth=psutil.Process(os.getpid()).create_time())
    retain_directory = False
    process = None
    try:
        command = [sys.executable, str(Path(entrypoint).absolute()), '--case', case, '--child', directory, '--child-token', nonce]
        if diagnostic:
            command.append('--diagnostic')
        environment = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONDONTWRITEBYTECODE='1',
            PYTHONPATH=str(Path(entrypoint).absolute().parents[1]))
        environment['SOUNDBOX_PREP_CANDIDATE_CHILD'] = json.dumps(binding)
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, env=environment, start_new_session=True)
        created = psutil.Process(process.pid).create_time()
        session_id = os.getsid(process.pid)
        group_id = os.getpgid(process.pid)
        assert session_id == process.pid == group_id
        output = queue.Queue()
        diagnostics = []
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
                    diagnostics.append('Child/session identity uncertain; no signal sent')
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
                        diagnostics.append(line)
                        diagnostics = diagnostics[-80:]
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
        if root_facts(Path(directory)) != root_identity:
            retain_directory = True
            abort = 'Owned generated root identity changed; cleanup refused'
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
        result = dict(case=case, diagnostic=diagnostic, events=events, peak_owned_rss_bytes=peak,
            child_exit=process.returncode, abort=abort, diagnostics=diagnostics,
            child_identity=dict(pid=process.pid, birth=created, session_id=session_id, group_id=group_id),
            root_identity=root_identity,
            signals_sent=signals_sent, remaining_descendants=remaining,
            retained_root=directory if retain_directory else None,
            native_upload='unmeasured: inert backend; no CoreAudio/Metal construction')
        emit(result)
        completed = any(event.get('event') == 'completed' and event.get('equal_outcomes') is True for event in events)
        return 0 if process.returncode == 0 and abort is None and completed else 1
    finally:
        if process is not None and process.poll() is None:
            retain_directory = True
        if not retain_directory and root_facts(Path(directory)) == root_identity:
            shutil.rmtree(directory)
        elif not retain_directory:
            emit(dict(event='cleanup_retained', root=directory, reason='Root identity changed before cleanup'))



@contextmanager
def isolated_main_window(stack, root, originals, *, diagnostic):
    """Baseline isolation with explicit generated-root identity checks, not a sandbox.

    The audit hook cannot observe native writes or an open dir_fd. Relative open
    writes therefore refuse; mutation events with dir_fd resolve its pinned parent.
    Concrete source/helper/process/network entrypoints are also blocked.
    """
    from desktop.app import MainWindow
    from desktop.native_deck import UnavailableDeckBackend

    active = [True]

    def forbidden(*_args, **_kwargs):
        raise AssertionError('Candidate attempted real source/device/app/network/SQL discovery')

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
            raise AssertionError('Generated directory descriptor lost its observed parent')
        return (resolved / candidate).resolve(strict=False)

    def filesystem_guard(event, arguments):
        if not active[0]:
            return
        if event == 'open':
            path, _mode, flags = arguments
            if not isinstance(path, (str, bytes, os.PathLike)):
                return
            absolute = Path(os.path.abspath(os.fsdecode(path)))
            resolved = absolute.resolve(strict=False)
            writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if writing and (not Path(os.fsdecode(path)).is_absolute() or not resolved.is_relative_to(root)):
                raise AssertionError('Candidate attempted outside-TEMP or relative open write')
            if absolute.suffix in ('.db', '.db-wal', '.db-shm') and not resolved.is_relative_to(root):
                raise AssertionError('Candidate attempted external source database read')
        elif event in ('os.mkdir', 'os.remove', 'os.rmdir', 'os.rename'):
            if event == 'os.rename':
                paths = ((arguments[0], arguments[2]), (arguments[1], arguments[3]))
            elif event == 'os.mkdir':
                paths = ((arguments[0], arguments[2]),)
            else:
                paths = ((arguments[0], arguments[1]),)
            for path, directory_fd in paths:
                if not mutation_path(path, directory_fd).is_relative_to(root):
                    raise AssertionError('Candidate attempted redirected/outside-TEMP mutation')

    def confined_track(track):
        assert str(track.path) in originals, 'Generated source received another audio path'

    sys.addaudithook(filesystem_guard)
    stack.callback(lambda: active.__setitem__(0, False))
    stack.enter_context(mock.patch.object(MainWindow, '_refresh_devices', lambda *_: None))
    stack.enter_context(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
    for target in ('soundbox.rekordbox_db.load_live', 'sqlite3.connect', 'socket.create_connection',
                   'psutil.process_iter', 'desktop.grid_controller.PilotGridStore',
                   'subprocess.Popen', 'subprocess.run', 'socket.socket',
                   'soundbox.native_cipher.key_connection', 'soundbox.mac_process.rekordbox_running',
                   'desktop.app.DeviceScanWorker'):
        stack.enter_context(mock.patch(target, side_effect=forbidden))
    def inert_backend(_wave, parent):
        return UnavailableDeckBackend('Generated inert candidate', parent)

    backend_control = None
    if diagnostic:
        # Keep the measured before/after recording control only in diagnostic.
        backend_control = stack.enter_context(mock.patch('desktop.player.NativeDeckBackend',
            side_effect=inert_backend))
    else:
        # A normal factory must not retain earlier PlayerBar/WaveformBar args.
        stack.enter_context(mock.patch('desktop.player.NativeDeckBackend', new=inert_backend))
    stack.enter_context(mock.patch('desktop.prep_controller.assert_rekordbox_closed', return_value=None))
    stack.enter_context(mock.patch('desktop.prep_controller.validate_track_path', side_effect=confined_track))
    yield backend_control


def backend_factory_mode(diagnostic):
    return 'recording MagicMock diagnostic control' if diagnostic else 'plain non-recording inert factory'


@dataclass
class GeneratedFixture:
    root: Path
    source: Path
    spec: dict
    jobs: list
    records: dict
    originals: dict
    library: object
    cues: object
    dat: bytes
    ext: bytes

    def initial_state(self):
        from soundbox import prep_edits
        return {'settings': {prep_edits.KEY: deepcopy(self.jobs),
            'analysis_results': deepcopy(self.records), 'rekordbox_db_path': str(self.source)}}


def assemble_fixture(root, case):
    """Same generated recipe as baseline; no copies of a large saved fixture."""
    from soundbox import analysis, prep_edits as prep, rekordbox_db, rekordbox_grid as grid
    from soundbox.library import Library, Track
    from tests import test_rekordbox_cues as cue_fixture
    from tests import test_rekordbox_grid as grid_fixture

    spec = recipe(case)
    assert case != 'stress', '400k candidate case is not authorized'
    source = root / 'master.db'
    source.write_bytes(SOURCE_SENTINEL)
    rows = [[i % 4 + 1, 39 + round(i * 60000 / spec['bpm']), float(spec['bpm'])]
            for i in range(spec['rows'])]
    assert rows[-1][1] < spec['duration'] * 1000
    dat = grid_fixture.primary(tuple(grid.Beat(row[0], round(row[2] * 100), row[1]) for row in rows))
    samples = spec['duration'] * 150
    ext = grid_fixture.container(
        grid_fixture.section(b'PQT2', bytes.fromhex('000000000100000200000000') + bytes(32), 56),
        grid_fixture.section(b'PWV3', struct.pack('>III', 1, samples, 0x960000) + bytes(samples), 24))
    cue_template = cue_fixture.snapshot()
    cue_template.track.update(Analysed=105, BPM=spec['bpm'] * 100, TrackInfoUpdated='6',
        AnalysisUpdated='2', Length=spec['duration'],
        AnalysisDataPath='/PIONEER/USBANLZ/generated/ANLZ0000.DAT')
    jobs, tracks, records, originals = [], {}, {}, {}
    selected_cues = None
    for index in range(spec['jobs']):
        tid = str(7 + index)
        audio = root / ('generated-' + tid + '.wav')
        audio.write_bytes(('Generated audio sentinel ' + tid).encode())
        originals[str(audio)] = audio.read_bytes()
        raw = dict(cue_template.track, ID=tid, FolderPath=str(audio), UUID=str(UUID(int=1000 + index)))
        cues = replace(cue_template, track=raw)
        if index == 0:
            selected_cues = cues
        tracks[tid] = Track(tid, 'Generated two-hour set ' + tid, '', audio.as_uri(), bpm=str(spec['bpm']),
            source_native_id=tid, source_uuid=raw['UUID'], source_analysis_path=str(root / 'generated-analysis'),
            info={'nativeFileType': 11, 'nativeAnalysisFlags': 105},
            **rekordbox_db.cue_snapshot_fields(cues))
        record = dict(engine=analysis.ENGINE, path=str(audio), epoch=analysis.identity(audio.stat()),
            size=audio.stat().st_size, sha256=hashlib.sha256(originals[str(audio)]).hexdigest(),
            duration=spec['duration'], bpm=spec['bpm'], key='8A', first_cue=None, beats=deepcopy(rows))
        analysis.validate_result(record)
        records[analysis.result_key(audio)] = record
        job = dict(version=2, id=str(UUID(int=2000 + index)), track_id=tid, path=str(audio),
            source=str(source), library_id='generated-grid-library', epoch=record['epoch'],
            sha256=record['sha256'], duration=spec['duration'], native_ready=True, grid=deepcopy(rows),
            cues=[], operations=[], prepared=None, error='', native_id=tid,
            source_uuid=raw['UUID'], native_path=str(audio))
        with mock.patch.object(prep, 'uuid4', return_value=UUID(int=3000 + index)):
            job = prep.operation(job, 'grid', 'shift', 1)
        if index:
            job['error'] = 'Generated retained backlog; no source dispatch'
        jobs.append(job)
    prep.validate(jobs)
    library = Library(tracks, [], source, source_kind='rekordbox-db', source_library_id='generated-grid-library')
    return GeneratedFixture(root, source, spec, jobs, records, originals, library, selected_cues, dat, ext)


class GeneratedGridStore:
    """Baseline in-memory native planner with durable prepared-request assertion.

    Its receipt is a generated fixture, not authority. No reader/SQL/native app is
    used. Reading full canonical JSON inside apply would add a candidate-only cost;
    use the actual worker-observed commit signature, as the baseline does.
    """
    def __init__(self, fixture, window, last_durable, mark):
        from tests import test_rekordbox_grid as grid_fixture
        self.fixture, self.window = fixture, window
        self.last_durable, self.mark = last_durable, mark
        self.dat, self.ext = fixture.dat, fixture.ext
        self.cues = deepcopy(fixture.cues)
        self.counter = dict(registry_id='localUpdateCount', int_1=41, updated_at='keep')
        self.file = grid_fixture.content_file(self.cues.track, self.dat)
        self.applied = []

    def snapshot(self):
        from soundbox import rekordbox_grid
        return rekordbox_grid.GridSnapshot(deepcopy(self.cues.track), self.dat, self.ext, deepcopy(self.file))

    def cue_snapshot(self):
        return deepcopy(self.cues)

    def apply(self, request):
        from dataclasses import asdict
        from soundbox import rekordbox_grid
        from soundbox.rekordbox_cue_store import _encode_row
        from soundbox.state_io import atomic_bytes
        from tests import test_rekordbox_cues as cue_fixture
        durable = self.last_durable['7']
        assert durable['prepared']['request'] == json.loads(json.dumps(asdict(request)))
        operation_id = durable['prepared']['operation_id']
        assert operation_id not in self.applied
        self.mark('generated_source_apply', operation_id=operation_id)
        delta = rekordbox_grid.plan_grid_edit(self.snapshot(), self.counter, request, timestamp=cue_fixture.STAMP)
        self.dat, self.ext = delta.dat, delta.ext
        if delta.changes:
            self.cues = replace(self.cues, track=delta.changes[0].after)
            self.counter = delta.changes[1].after
            if len(delta.changes) > 2:
                self.file = delta.changes[2].after
        after = self.snapshot()
        receipt = dict(format='soundbox-native-grid-v1', source=str(self.fixture.source),
            library_id=self.fixture.library.source_library_id, track_id='7',
            source_file_id=[self.fixture.source.stat().st_dev, self.fixture.source.stat().st_ino],
            request=asdict(request), outcome='committed', track_after=_encode_row(after.track),
            content_file_after=_encode_row(after.content_file),
            files={role: dict(after=hashlib.sha256(raw).hexdigest())
                   for role, raw in (('DAT', after.dat), ('EXT', after.ext))})
        recovery = self.window.tag_controller._write_root(self.fixture.library)
        recovery.mkdir(parents=True, exist_ok=True)
        atomic_bytes(recovery / 'grid-completed.json', json.dumps(receipt).encode())
        self.applied.append(operation_id)


def _expected_body_counter_calibration(reuse):
    """Scalar monitor calibration; neither branch issues a domain fact."""
    if reuse:
        result = 'calibration fact'
    else:
        result = 'calibration fallback'
    return result


class CandidateCounters(StructuralCounters):
    """Named row visits/submissions, separate from uncounted C iteration work.

    All timing evidence comes from counters-off trials. Recursive Python wrappers
    count row-shaped values actually passed to each operation, including early
    returns; materializations count returned new row containers; memo/cache/immutable/owner
    hits and raised calls are separate. Partial allocations on raised calls are
    not measured. Cached-helper container visits never mean exact beat-row visits.
    Whole-job hash submissions overlap component submissions and are not summed
    into a fictional unique-row total. Phase totals always include presentation.
    """
    COUNTER_MANIFEST = {
        'named_python_loops': ['prep_edits.validate', 'rekordbox_grid._validated', 'WaveformBar.set_grid'],
        'row_visits': ['mutation_domain._build', 'mutation_domain._freeze', 'mutation_domain._plain',
                       'prep_grid_admission._plain', 'grid_edit_intents._require_frozen', 'state_repository._same_json'],
        'row_materializations': ['mutation_domain._build', 'mutation_domain._freeze',
                                 'mutation_domain._plain', 'prep_grid_admission._plain',
                                 'PlayerBar.refresh_live_grid supported returned row identities'],
        'row_return_classification': ['new materialization', 'memo hit', 'immutable hit',
            'cached snapshot hit', 'observed owner hit', 'raised call', 'validation return'],
        'cached_helper': ['local LINE at identity=id(source): actual generic container-pair visits',
            'candidate calls/success/conflict/raised', 'returned memo-binding cardinality'],
        'private_json': ['_validate_private_json local LINE identity=id(value): generic container visits',
            'validator recursive calls/visited-alias hits/cycle refusals/raised invocations',
            'freeze_private_json actual public calls/success/refusal/other raised calls',
            'freeze_private_json_with_alias_check actual companion calls/alias-free/aliased/refusal/other raised',
            'validator bool False is successful alias detection, never a refusal; no new cache authority'],
        'zero_shift_eligibility': ['_zero_shift_noop local LINE number=row[0]: actual row prefix',
            'calls/true/false/raised; separate from legacy three-loop aggregate'],
        'record_patch': ['actual prepare_record_list_patch calls/raised and full eager wire bytes',
            'actual _compiled_record_recipe returned non-None hit/None fallback/raised, never inferred',
            'selected own JSON calls/bytes inside explicit preparer excluding nested wire encoder',
            'actual registry clear calls/empty returns; no private recipe retained or exported'],
        'prep_record_update': ['actual prepare_prep_record_update returned exact capsule/StatePatch fallback/raised',
            'actual commit_prep_record_update returned exact owned/ordinary receipt/raised',
            'actual quota bound scalar: proved within limit/over limit/uncertain; never anchor-return authority',
            'pure wire encoder separates quota empty frame/pending nonempty list/pending empty list/generic',
            'pending job cardinality is metadata only, never row visits; all encoded bytes remain counted'],
        'player_live_grid': ['actual returned _live_grid tuple change, never native return truthiness',
            'structural observer row-identity pairs for exact list/tuple/FrozenList sequences only',
            'positionwise returned-row new identity vs incoming identity reuse; observer pairs are not source row visits',
            'unclassified input/row/length/raised cases separate; generators/custom iterators not preconsumed'],
        'rows_submitted': ['prep_edits.digest(grid)', 'prep_edits.digest(dict containing grid)',
                           'prep_grid_admission._body_digest', 'prep_grid_admission._component_digest(grid)'],
        'expected_body_fact': ['actual _compose_request local LINE expected_body_digest=facts[4]: reuse branch',
            'actual local LINE expected_body_digest=_body_digest(expected): hashing fallback branch',
            'branch events are scalar counts, not row visits or authority; SourceAck/raw retain hashing',
            'independent scalar branch calibration; genuine eligibility comes from actual producer trials'],
        'bytes': ['json.dumps encoded UTF-8', 'json.loads input', 'StateRepository prepared patch payload'],
        'phases': ['cold_ingress', 'selected_preparation', 'gesture', 'teardown'],
        'not_counted': ['C JSON encoder/decoder iterations', 'C comparisons', 'GIL hold durations',
                        'native decoder/writer/deck uploads', 'cached-helper primitive pairs',
                        'cached-helper beat-row classification', 'partial allocations on raised calls',
                        'Python presentation outer/shallow row-list copies and sorted times in _with_live_grid; '
                        'refresh_live_grid row work for unclassified inputs',
                        'private validator primitive visits are not classified as beat rows',
                        'diagnostic public compose wrapper omits indexed factory/private core attribution'],
    }

    def __init__(self):
        super().__init__()
        self.phase = 'inactive'
        self.by_phase = defaultdict(int)
        self.local_line_counters = {}
        self.branch_line_counters = {}
        self.record_context = threading.local()

    def add(self, name, count=1):
        super().add(name, count)
        if self.active:
            thread = 'gui' if threading.get_ident() == self.main else 'worker'
            self.by_phase[self.phase + ':' + thread + ':' + name] += count

    def line_event(self, code, line):
        branches = self.branch_line_counters.get(code)
        if branches is not None:
            counter = branches.get(line)
            if counter is None:
                return sys.monitoring.DISABLE
            self.add(counter)
            return None
        if line != self.lines[code]:
            return sys.monitoring.DISABLE
        if self.active:
            counter = self.local_line_counters.get(code)
            if counter is not None:
                self.add(counter)
            else:
                self.add('python_row_loop_bodies')
                self.add('loop_' + code.co_qualname)
        return None

    def install(self, stack, prep, grid, waveform):
        from soundbox import grid_edit_intents, mutation_domain, prep_grid_admission, state_repository
        from soundbox.prep_record_update import PrepRecordUpdate, PrepRecordCommit
        from desktop.player import PlayerBar
        original_cached_memo = mutation_domain._cached_freeze_memo
        original_private_validator = mutation_domain._validate_private_json
        original_private_freeze = mutation_domain.freeze_private_json
        original_alias_check = mutation_domain.freeze_private_json_with_alias_check
        original_zero_shift = prep_grid_admission._zero_shift_noop
        for function, marker, counter in (
            (original_cached_memo, 'identity = id(source)', 'cached_freeze_container_pair_visits'),
            (original_private_validator, 'identity = id(value)', 'private_json_container_visits'),
            (original_zero_shift, 'number = row[0]', 'zero_shift_eligibility_row_visits'),
        ):
            lines, first = inspect.getsourcelines(function)
            code = function.__code__
            self.lines[code] = first + next(index for index, line in enumerate(lines) if marker in line)
            self.local_line_counters[code] = counter
        for function, markers in (
            (prep_grid_admission._compose_request, {
                'expected_body_digest = facts[4]': 'expected_body_fact_hits',
                'expected_body_digest = _body_digest(expected)': 'expected_body_fact_fallbacks'}),
            (_expected_body_counter_calibration, {
                "result = 'calibration fact'": 'expected_body_fact_hits',
                "result = 'calibration fallback'": 'expected_body_fact_fallbacks'}),
        ):
            lines, first = inspect.getsourcelines(function)
            branches = {}
            for marker, counter in markers.items():
                matches = [first + index for index, line in enumerate(lines) if marker in line]
                assert len(matches) == 1, (function.__qualname__, marker, matches)
                branches[matches[0]] = counter
            code = function.__code__
            self.lines[code] = min(branches)
            self.branch_line_counters[code] = branches
        super().install(stack, prep, grid, waveform)

        original_live_grid = PlayerBar.refresh_live_grid
        sequence_types = (list, tuple, mutation_domain.FrozenList)

        def live_grid(bar, track_id, path, beats, bpm):
            self.add('player_live_grid_refresh_calls')
            before = getattr(bar, '_live_grid', None)
            try:
                result = original_live_grid(bar, track_id, path, beats, bpm)
            except Exception:
                self.add('player_live_grid_raised_calls')
                raise
            after = getattr(bar, '_live_grid', None)
            if after is before:
                self.add('player_live_grid_no_publication')
                return result
            self.add('player_live_grid_publications')
            if type(beats) not in sequence_types:
                self.add('player_live_grid_unclassified_inputs')
                return result
            if type(after) is not tuple or len(after) != 2 or type(after[0]) not in sequence_types:
                self.add('player_live_grid_unclassified_outputs')
                return result
            rows = after[0]
            if len(rows) != len(beats):
                self.add('player_live_grid_mismatched_lengths')
                return result
            # Deliberate structural-only observer work AFTER the actual call.
            # No generator/custom iterator is consumed for classification.
            for returned, incoming in zip(rows, beats):
                self.add('player_live_grid_observed_row_identity_pairs')
                if type(returned) not in sequence_types or type(incoming) not in sequence_types:
                    self.add('player_live_grid_unclassified_rows')
                elif returned is incoming:
                    self.add('player_live_grid_row_reuses')
                else:
                    self.add('player_live_grid_row_materializations')
            return result
        stack.enter_context(mock.patch.object(PlayerBar, 'refresh_live_grid', live_grid))

        original_record_prepare = state_repository.StateRepository.prepare_record_list_patch
        original_update_prepare = state_repository.StateRepository.prepare_prep_record_update
        original_update_commit = state_repository.StateRepository.commit_prep_record_update
        original_bound = state_repository.StateRepository._prep_record_wire_bound
        original_recipe = state_repository.StateRepository._compiled_record_recipe
        original_clear = state_repository.StateRepository._clear_compiled_record_patches
        original_encode = state_repository._encode_patch_payload
        tracked_dumps, tracked_loads = json.dumps, json.loads

        def record_prepare(target, path, values, *, changed_id, base):
            self.add('record_list_prepare_calls')
            previous = getattr(self.record_context, 'preparer', False)
            self.record_context.preparer = True
            try:
                return original_record_prepare(target, path, values, changed_id=changed_id, base=base)
            except Exception:
                self.add('record_list_prepare_raised_calls')
                raise
            finally:
                self.record_context.preparer = previous

        def encode_patch(rows, removed):
            self.add('eager_patch_wire_encode_calls')
            category = 'generic'
            if type(rows) in (tuple, list) and len(rows) == 1:
                row = rows[0]
                if (type(row) in (tuple, list) and len(row) == 2
                        and type(row[0]) is tuple and row[0] == ('settings', 'pending_prep_edits')
                        and type(row[1]) in (tuple, list, mutation_domain.FrozenList)):
                    cardinality = len(row[1])
                    if cardinality:
                        category = 'pending_list'
                    elif getattr(self.record_context, 'bound', False):
                        category = 'quota_empty_frame'
                    else:
                        category = 'pending_empty_list'
                    self.add('patch_wire_' + category + '_job_cardinality', cardinality)
            self.add('patch_wire_' + category + '_encode_calls')
            previous = getattr(self.record_context, 'wire', False)
            self.record_context.wire = True
            try:
                result = original_encode(rows, removed)
            except Exception:
                self.add('eager_patch_wire_raised_calls')
                self.add('patch_wire_' + category + '_raised_calls')
                raise
            finally:
                self.record_context.wire = previous
            self.add('eager_patch_wire_encoded_bytes', len(result))
            self.add('patch_wire_' + category + '_encoded_bytes', len(result))
            return result

        def prepare_update(target, values, *, changed_id, base):
            self.add('prep_record_prepare_calls')
            previous = getattr(self.record_context, 'preparer', False)
            self.record_context.preparer = True
            try:
                result = original_update_prepare(target, values, changed_id=changed_id, base=base)
            except Exception:
                self.add('prep_record_prepare_raised_calls')
                raise
            finally:
                self.record_context.preparer = previous
            if type(result) is PrepRecordUpdate:
                self.add('prep_record_prepare_capsules')
            elif type(result) is state_repository.StatePatch:
                self.add('prep_record_prepare_ordinary_fallbacks')
            else:
                self.add('prep_record_prepare_unclassified_returns')
            return result

        def commit_update(target, update):
            self.add('prep_record_commit_calls')
            try:
                result = original_update_commit(target, update)
            except Exception:
                self.add('prep_record_commit_raised_calls')
                raise
            if type(result) is PrepRecordCommit:
                self.add('prep_record_commit_owned_receipts')
            elif type(result) is state_repository.StateCommit:
                self.add('prep_record_commit_ordinary_receipts')
            else:
                self.add('prep_record_commit_unclassified_returns')
            return result

        def wire_bound(target, values, before, replacement_position, selected_size):
            self.add('prep_wire_bound_calls')
            previous = getattr(self.record_context, 'bound', False)
            self.record_context.bound = True
            try:
                result = original_bound(target, values, before, replacement_position, selected_size)
            except Exception:
                self.add('prep_wire_bound_raised_calls')
                raise
            finally:
                self.record_context.bound = previous
            if result is None:
                self.add('prep_wire_bound_uncertain_returns')
            elif type(result) is int and 0 <= result <= state_repository._MAX_STATE_BYTES:
                self.add('prep_wire_bound_proven_returns')
            elif type(result) is int and result > state_repository._MAX_STATE_BYTES:
                self.add('prep_wire_bound_over_limit_returns')
            else:
                self.add('prep_wire_bound_unclassified_returns')
            return result

        def selected_dumps(value, *args, **kwargs):
            selected = (getattr(self.record_context, 'preparer', False)
                        and not getattr(self.record_context, 'wire', False))
            if selected:
                self.add('record_selected_json_encode_calls')
            result = tracked_dumps(value, *args, **kwargs)
            if selected:
                self.add('record_selected_json_encoded_bytes', len(result.encode()))
            return result

        def selected_loads(value, *args, **kwargs):
            if (getattr(self.record_context, 'preparer', False)
                    and not getattr(self.record_context, 'wire', False)):
                self.add('record_selected_json_parse_calls')
                self.add('record_selected_json_decoded_bytes',
                    len(value.encode() if isinstance(value, str) else value))
            return tracked_loads(value, *args, **kwargs)

        def record_recipe(target, patch):
            self.add('compiled_record_recipe_calls')
            try:
                result = original_recipe(target, patch)
            except Exception:
                self.add('compiled_record_recipe_raised_calls')
                raise
            self.add('compiled_record_recipe_hits' if result is not None else 'compiled_record_recipe_fallbacks')
            return result

        def clear_records(target):
            self.add('compiled_record_clear_calls')
            result = original_clear(target)
            if not target._compiled_record_patches and not target._prep_record_updates:
                self.add('compiled_record_clear_empty_returns')
            return result

        stack.enter_context(mock.patch.object(state_repository.StateRepository, 'prepare_record_list_patch', record_prepare))
        stack.enter_context(mock.patch.object(state_repository.StateRepository, 'prepare_prep_record_update', prepare_update))
        stack.enter_context(mock.patch.object(state_repository.StateRepository, 'commit_prep_record_update', commit_update))
        stack.enter_context(mock.patch.object(state_repository.StateRepository, '_prep_record_wire_bound', wire_bound))
        stack.enter_context(mock.patch.object(state_repository.StateRepository, '_compiled_record_recipe', record_recipe))
        stack.enter_context(mock.patch.object(state_repository.StateRepository, '_clear_compiled_record_patches', clear_records))
        stack.enter_context(mock.patch.object(state_repository, '_encode_patch_payload', encode_patch))
        stack.enter_context(mock.patch.object(json, 'dumps', selected_dumps))
        stack.enter_context(mock.patch.object(json, 'loads', selected_loads))

        def private_validator(value, active, visited):
            self.add('private_json_validator_calls')
            container = type(value) in (dict, list)
            cycle = container and id(value) in active
            alias = container and id(value) in visited and not cycle
            try:
                result = original_private_validator(value, active, visited)
            except Exception:
                self.add('private_json_validator_raised_invocations')
                if cycle:
                    self.add('private_json_cycle_refusals')
                raise
            if alias:
                self.add('private_json_visited_alias_hits')
            if result is True:
                self.add('private_json_validator_alias_free_returns')
            elif result is False:
                self.add('private_json_validator_aliased_returns')
            return result

        def private_freeze(value):
            self.add('private_json_freeze_calls')
            try:
                result = original_private_freeze(value)
            except ValueError as error:
                if type(error) is ValueError:
                    self.add('private_json_freeze_refusals')
                else:
                    self.add('private_json_freeze_other_raised_calls')
                raise
            except Exception:
                self.add('private_json_freeze_other_raised_calls')
                raise
            self.add('private_json_freeze_successes')
            return result

        def private_alias_check(value):
            self.add('private_json_alias_check_calls')
            try:
                result = original_alias_check(value)
            except ValueError as error:
                if type(error) is ValueError:
                    self.add('private_json_alias_check_refusals')
                else:
                    self.add('private_json_alias_check_other_raised_calls')
                raise
            except Exception:
                self.add('private_json_alias_check_other_raised_calls')
                raise
            if result[1] is True:
                self.add('private_json_alias_check_alias_free_returns')
            elif result[1] is False:
                self.add('private_json_alias_check_aliased_returns')
            return result

        def zero_shift(rows):
            self.add('zero_shift_eligibility_calls')
            try:
                result = original_zero_shift(rows)
            except Exception:
                self.add('zero_shift_eligibility_raised_calls')
                raise
            self.add('zero_shift_eligibility_true' if result else 'zero_shift_eligibility_false')
            return result

        stack.enter_context(mock.patch.object(mutation_domain, '_validate_private_json', private_validator))
        stack.enter_context(mock.patch.object(mutation_domain, 'freeze_private_json', private_freeze))
        # Admission imports this function by name: observe that actual alias too.
        stack.enter_context(mock.patch.object(prep_grid_admission, 'freeze_private_json', private_freeze))
        stack.enter_context(mock.patch.object(mutation_domain, 'freeze_private_json_with_alias_check', private_alias_check))
        stack.enter_context(mock.patch.object(prep_grid_admission, 'freeze_private_json_with_alias_check', private_alias_check))
        stack.enter_context(mock.patch.object(prep_grid_admission, '_zero_shift_noop', zero_shift))

        def cached_memo(value, cached, memo):
            self.add('cached_freeze_candidates')
            try:
                result = original_cached_memo(value, cached, memo)
            except Exception:
                self.add('cached_freeze_raised_calls')
                raise
            if result is None:
                self.add('cached_freeze_conflicts')
            else:
                self.add('cached_freeze_successes')
                self.add('cached_freeze_returned_memo_bindings', len(result))
            return result
        stack.enter_context(mock.patch.object(mutation_domain, '_cached_freeze_memo', cached_memo))
        for module, name, copied in (
            (mutation_domain, '_build', 'observed'), (mutation_domain, '_freeze', 'frozen'),
            (mutation_domain, '_plain', 'plain'), (prep_grid_admission, '_plain', 'plain'),
            (grid_edit_intents, '_require_frozen', None),
        ):
            original = getattr(module, name)
            label = module.__name__.rsplit('.', 1)[-1] + '.' + name

            def wrapped(value, *args, _original=original, _label=label, _copied=copied,
                        _module=module, _name=name, **kwargs):
                row = self.beat_row(value)
                previous = None
                cached_result = None
                revision = None
                if row:
                    self.add(_label + '_row_visits')
                    if _module is mutation_domain:
                        position = 1 if _name == '_build' else 0
                        memo = args[position] if len(args) > position else kwargs.get('memo')
                        if isinstance(memo, dict):
                            previous = memo.get(id(value))
                    if _copied == 'frozen' and isinstance(value, mutation_domain.ObservedList):
                        revision = value.revision
                        cached = getattr(value, '_frozen_cache', None)
                        if cached is not None and not revision % 2 and cached[0] == revision:
                            cached_result = cached[1]
                try:
                    result = _original(value, *args, **kwargs)
                except Exception:
                    if row:
                        self.add(_label + '_row_raised_calls')
                    raise
                if not row:
                    return result
                if _copied is None:
                    self.add(_label + '_row_validation_returns')
                elif _copied == 'observed' and result is value:
                    self.add(_label + '_row_observed_owner_hits')
                elif _copied == 'frozen' and result is value:
                    self.add(_label + '_row_immutable_hits')
                elif previous is not None and result is previous:
                    self.add(_label + '_row_memo_hits')
                elif cached_result is not None and result is cached_result:
                    # Classify the actual returned identity, not source validity
                    # after return. A later mutation cannot invent allocation.
                    self.add(_label + '_row_cached_hits')
                else:
                    self.add(_label + '_row_materializations')
                return result
            stack.enter_context(mock.patch.object(module, name, wrapped))
        original_same_json = state_repository._same_json

        def same_json(left, right):
            if self.beat_row(left):
                self.add('state_repository._same_json_row_visits')
            return original_same_json(left, right)
        stack.enter_context(mock.patch.object(state_repository, '_same_json', same_json))
        original_digest = prep.digest  # Keep baseline's grid-list submission counter.

        def digest(value):
            if isinstance(value, dict) and isinstance(value.get('grid'), list):
                self.add('dict_grid_hash_rows_submitted', len(value['grid']))
            return original_digest(value)
        stack.enter_context(mock.patch.object(prep, 'digest', digest))
        original_body = prep_grid_admission._body_digest
        original_component = prep_grid_admission._component_digest

        def body(job):
            self.add('admission_body_hash_rows_submitted', len(job['grid']))
            return original_body(job)

        def component(job, name):
            if job is not None and name == 'grid':
                self.add('admission_component_hash_rows_submitted', len(job['grid']))
            return original_component(job, name)
        stack.enter_context(mock.patch.object(prep_grid_admission, '_body_digest', body))
        stack.enter_context(mock.patch.object(prep_grid_admission, '_component_digest', component))

    def snapshot(self):
        return {'totals': dict(self.counts), 'phases': dict(self.by_phase)}


def calibrate_live_grid_counters(fixture, expect_counts):
    """Actual presentation method with real geometry and a transport-free host."""
    from desktop.player import PlayerBar, WaveformBar
    from soundbox.mutation_domain import observe

    class InertNative:
        result = True
        calls = 0
        rows = None

        def set_grid(self, rows, generation):
            self.calls += 1
            self.rows = rows
            self.generation = generation
            return self.result

    class SafeHost:
        _with_live_grid = PlayerBar._with_live_grid

        def _update_transport(self):
            self.transport_updates += 1

    host = SafeHost()
    host._track_id = 'counter-track'
    host._src_path = str(fixture.root / 'counter-track.wav')
    host._live_grid = None
    host._analysis_parts = {}
    host._analysis_generation = 17
    host.transport_updates = 0
    host.wave = WaveformBar()
    host.player = InertNative()
    expected_times = [39, 508, 977]
    try:
        raw = [[1, 39, 128.0], [2, 508, 128.0], [3, 977, 128.0]]
        result = expect_counts('player_raw_returned_rows_detach',
            lambda: PlayerBar.refresh_live_grid(host, host._track_id, host._src_path, raw, 128), {
                'gui_player_live_grid_publications': 1,
                'gui_player_live_grid_observed_row_identity_pairs': 3,
                'gui_player_live_grid_row_materializations': 3,
                'gui_player_live_grid_row_reuses': 0})
        assert result is True
        assert host._live_grid[0] is not raw
        assert all(returned is not incoming for returned, incoming in zip(host._live_grid[0], raw))
        raw[0][1] = 40
        assert host._live_grid[0][0][1] == 39
        assert host.wave._beat_times == expected_times
        frozen = observe([[1, 39, 128.0], [2, 508, 128.0], [3, 977, 128.0]]).frozen_snapshot()
        expect_counts('player_genuine_frozen_rows_retained',
            lambda: PlayerBar.refresh_live_grid(host, host._track_id, host._src_path, frozen, 128), {
                'gui_player_live_grid_publications': 1,
                'gui_player_live_grid_observed_row_identity_pairs': 3,
                'gui_player_live_grid_row_materializations': 0,
                'gui_player_live_grid_row_reuses': 3})
        assert host._live_grid[0] is frozen and host.player.rows is frozen
        assert host.player.generation == 17 and host.wave._beat_times == expected_times
        previous = host._live_grid
        native_calls = host.player.calls

        class OnceRows:
            calls = 0

            def __iter__(self):
                self.calls += 1
                assert self.calls == 1, 'Observer consumed a custom iterator again'
                return iter([[1, 39, 128.0], [2, 508, 128.0], [3, 977, 128.0]])
        rejected_input = OnceRows()
        refused = expect_counts('player_ownership_rejection_is_not_publication',
            lambda: PlayerBar.refresh_live_grid(host, 'another-track', host._src_path, rejected_input, 128), {
                'gui_player_live_grid_no_publication': 1,
                'gui_player_live_grid_publications': 0,
                'gui_player_live_grid_observed_row_identity_pairs': 0})
        assert refused is False and host._live_grid is previous
        assert rejected_input.calls == 0 and host.player.calls == native_calls
        host.player.result = False
        native_false = expect_counts('player_native_false_still_publishes',
            lambda: PlayerBar.refresh_live_grid(host, host._track_id, host._src_path,
                ([1, 39, 128.0], [2, 508, 128.0], [3, 977, 128.0]), 128), {
                'gui_player_live_grid_publications': 1,
                'gui_player_live_grid_no_publication': 0,
                'gui_player_live_grid_observed_row_identity_pairs': 3,
                'gui_player_live_grid_row_materializations': 3})
        assert native_false is False and host._live_grid is not previous
        assert host.wave._beat_times == expected_times
        custom = OnceRows()
        expect_counts('player_custom_iterator_work_is_unclassified',
            lambda: PlayerBar.refresh_live_grid(host, host._track_id, host._src_path, custom, 128), {
                'gui_player_live_grid_publications': 1,
                'gui_player_live_grid_unclassified_inputs': 1,
                'gui_player_live_grid_observed_row_identity_pairs': 0})
        assert custom.calls == 1 and host.wave._beat_times == expected_times
    finally:
        host.wave.close()
        host.wave.deleteLater()


def calibrate_record_patch_counters(metrics, fixture, expect_counts):
    """Tiny real record-store controls; no native/domain witness is fabricated.

    The records are generic synthetic JSON, not accepted native prep jobs. These
    controls calibrate actual producer observations, not performance or recovery.
    """
    from soundbox import mutation_domain
    from soundbox.state_repository import InvalidState, StateRepository, read_state

    path = ('settings', 'pending_prep_edits')
    with tempfile.TemporaryDirectory(prefix='record-counter-', dir=fixture.root) as directory:
        repository = StateRepository(Path(directory) / 'library.json')
        repository.save({'settings': {path[1]: [
            {'id': 'selected', 'value': 0}, {'id': 'keep', 'value': 2}]}})

        def inputs(value, *, changed='selected', verify=True):
            proof, values = repository.capture_selected_values((path,))
            frozen = mutation_domain.observe(values[path]).frozen_snapshot()
            unchanged = {(*path, index): row for index, row in enumerate(frozen) if row['id'] != changed}
            if verify:
                repository.verify_selected_values(unchanged, missing=((*path, len(frozen)),))
            after = mutation_domain.observe({'id': changed, 'value': value}).frozen_snapshot()
            return proof, [after if row['id'] == changed else row for row in frozen]

        def prepare(proof, rows, *, changed='selected'):
            return repository.prepare_record_list_patch(path, rows, changed_id=changed, base=proof)

        proof, rows = inputs(3)
        wire_before = metrics.counts['gui_eager_patch_wire_encoded_bytes']
        patch = expect_counts('record_prepare_actual_selected_json', lambda: prepare(proof, rows), {
            'gui_record_list_prepare_calls': 1,
            'gui_eager_patch_wire_encode_calls': 1,
            'gui_record_selected_json_encode_calls': 1,
            'gui_record_selected_json_parse_calls': 1})
        assert metrics.counts['gui_eager_patch_wire_encoded_bytes'] - wire_before == len(patch._payload)
        assert len(repository._compiled_record_patches) == 1
        expect_counts('record_compiled_producer_hit', lambda: repository.commit_patch(patch), {
            'gui_compiled_record_recipe_calls': 1,
            'gui_compiled_record_recipe_hits': 1,
            'gui_compiled_record_recipe_fallbacks': 0,
            'gui_compiled_record_clear_calls': 1,
            'gui_compiled_record_clear_empty_returns': 1})
        assert not repository._compiled_record_patches
        assert read_state(repository.path)['settings'][path[1]][0]['value'] == 3

        # Equal copied Frozen rows miss the existing exact-identity proof cache.
        proof, rows = inputs(4, verify=False)
        no_hint = expect_counts('record_cache_miss_has_no_selected_codec', lambda: prepare(proof, rows), {
            'gui_record_selected_json_encode_calls': 0,
            'gui_record_selected_json_parse_calls': 0})
        assert not repository._compiled_record_patches
        expect_counts('record_actual_no_hint_fallback', lambda: repository.commit_patch(no_hint), {
            'gui_compiled_record_recipe_calls': 1,
            'gui_compiled_record_recipe_hits': 0,
            'gui_compiled_record_recipe_fallbacks': 1})

        proof, rows = inputs(5)
        failed = prepare(proof, rows)
        expect_counts('record_failed_attempt_clears_hint',
            lambda: repository.commit_patch(failed, library_cache=b''), {
                'gui_compiled_record_recipe_calls': 0,
                'gui_compiled_record_clear_calls': 1,
                'gui_compiled_record_clear_empty_returns': 1}, InvalidState)
        assert not repository._compiled_record_patches
        expect_counts('record_same_patch_retry_is_ordinary', lambda: repository.commit_patch(failed), {
            'gui_compiled_record_recipe_hits': 0,
            'gui_compiled_record_recipe_fallbacks': 1})

        proof, rows = inputs(6)
        older = prepare(proof, rows)
        newer_rows = [mutation_domain.observe({'id': 'selected', 'value': 7}).frozen_snapshot(), rows[1]]
        newer = prepare(proof, newer_rows)
        assert len(repository._compiled_record_patches) == 1
        expect_counts('record_evicted_patch_actual_fallback', lambda: repository.commit_patch(older), {
            'gui_compiled_record_recipe_hits': 0,
            'gui_compiled_record_recipe_fallbacks': 1})
        assert newer._token is proof._token  # Its ordinary token is now stale.
        assert not repository._compiled_record_patches
        assert read_state(repository.path)['settings'][path[1]][0]['value'] == 6

        proof, rows = inputs(8)
        retiring = expect_counts('record_retirement_has_no_selected_codec',
            lambda: prepare(proof, rows[1:]), {
                'gui_record_selected_json_encode_calls': 0,
                'gui_record_selected_json_parse_calls': 0})
        expect_counts('record_retirement_actual_hit', lambda: repository.commit_patch(retiring), {
            'gui_compiled_record_recipe_hits': 1,
            'gui_compiled_record_recipe_fallbacks': 0})
        assert read_state(repository.path)['settings'][path[1]] == [{'id': 'keep', 'value': 2}]

        proof, rows = inputs(9, changed='keep')
        identity_patch = prepare(proof, rows, changed='keep')
        copied = replace(identity_patch)

        def is_hit(value):
            # Only a scalar crosses the observation boundary, never the recipe.
            return repository._compiled_record_recipe(value) is not None
        original_hit = expect_counts('record_original_identity_hits', lambda: is_hit(identity_patch), {
            'gui_compiled_record_recipe_hits': 1,
            'gui_compiled_record_recipe_fallbacks': 0})
        copied_hit = expect_counts('record_copied_identity_has_no_hint', lambda: is_hit(copied), {
            'gui_compiled_record_recipe_hits': 0,
            'gui_compiled_record_recipe_fallbacks': 1})
        assert original_hit is True and copied_hit is False
        repository._clear_compiled_record_patches()

        # A genuine abandoned owner cycle retires through the actual weakref
        # callback. This is outside the lock; the allocation-race probe is a
        # separate reviewed receipt, not repeated inside benchmark calibration.
        gc_enabled = gc.isenabled()
        gc.disable()
        try:
            gc_patch = prepare(proof, rows, changed='keep')
            reference = weakref.ref(gc_patch)
            holder = [gc_patch]
            holder.append(holder)
            del holder, gc_patch
            assert reference() is not None
            gc.collect()
            assert reference() is None and not repository._compiled_record_patches
        finally:
            if gc_enabled:
                gc.enable()
        expect_counts('record_gc_retired_hint_actual_fallback', lambda: is_hit(identity_patch), {
            'gui_compiled_record_recipe_hits': 0,
            'gui_compiled_record_recipe_fallbacks': 1})

        last_retirement = expect_counts('record_last_retirement_has_no_selected_codec',
            lambda: prepare(proof, [], changed='keep'), {
                'gui_record_selected_json_encode_calls': 0,
                'gui_record_selected_json_parse_calls': 0})
        expect_counts('record_empty_recipe_is_actual_hit', lambda: repository.commit_patch(last_retirement), {
            'gui_compiled_record_recipe_hits': 1,
            'gui_compiled_record_recipe_fallbacks': 0,
            'gui_compiled_record_clear_calls': 1,
            'gui_compiled_record_clear_empty_returns': 1})
        assert not repository._compiled_record_patches
        assert read_state(repository.path)['settings'][path[1]] == []


def calibrate_prep_update_counters(fixture, expect_counts):
    """Real generic-record capsule API controls; no GUI/native witness."""
    from soundbox import mutation_domain
    from soundbox.prep_record_update import PrepRecordUpdate, PrepRecordCommit
    from soundbox.state_io import StateChangedError
    from soundbox.state_repository import StateRepository, StatePatch, StateCommit, read_state

    path = ('settings', 'pending_prep_edits')
    with tempfile.TemporaryDirectory(prefix='prep-update-counter-', dir=fixture.root) as directory:
        repository = StateRepository(Path(directory) / 'library.json')
        repository.save({'settings': {path[1]: [
            {'id': 'selected', 'value': 0}, {'id': 'keep', 'value': 2}]}})

        def inputs(value, *, changed='selected', verify=True):
            proof, values = repository.capture_selected_values((path,))
            frozen = mutation_domain.observe(values[path]).frozen_snapshot()
            unchanged = {(*path, index): row for index, row in enumerate(frozen) if row['id'] != changed}
            if verify:
                repository.verify_selected_values(unchanged, missing=((*path, len(frozen)),))
            after = mutation_domain.observe({'id': changed, 'value': value}).frozen_snapshot()
            return proof, [after if row['id'] == changed else row for row in frozen]

        def prepare(proof, rows, *, changed='selected'):
            return repository.prepare_prep_record_update(rows, changed_id=changed, base=proof)

        proof, rows = inputs(3)
        update = expect_counts('prep_update_selected_codec_and_frame', lambda: prepare(proof, rows), {
            'gui_prep_record_prepare_calls': 1,
            'gui_prep_record_prepare_capsules': 1,
            'gui_prep_record_prepare_ordinary_fallbacks': 0,
            'gui_record_selected_json_encode_calls': 1,
            'gui_record_selected_json_parse_calls': 1,
            'gui_patch_wire_quota_empty_frame_encode_calls': 1,
            'gui_patch_wire_pending_list_encode_calls': 0,
            'gui_prep_wire_bound_proven_returns': 1})
        assert type(update) is PrepRecordUpdate and not hasattr(update, '_payload')
        receipt = expect_counts('prep_update_owned_receipt',
            lambda: repository.commit_prep_record_update(update), {
                'gui_prep_record_commit_calls': 1,
                'gui_prep_record_commit_owned_receipts': 1,
                'gui_prep_record_commit_ordinary_receipts': 0,
                'gui_compiled_record_recipe_calls': 0})
        assert type(receipt) is PrepRecordCommit and not hasattr(receipt, 'patch')
        assert repository.current_commit(receipt)
        assert read_state(repository.path)['settings'][path[1]][0]['value'] == 3
        assert not repository._prep_record_updates and not repository._compiled_record_patches

        proof, rows = inputs(4, verify=False)
        fallback = expect_counts('prep_update_cache_miss_actual_eager', lambda: prepare(proof, rows), {
            'gui_prep_record_prepare_capsules': 0,
            'gui_prep_record_prepare_ordinary_fallbacks': 1,
            'gui_record_list_prepare_calls': 1,
            'gui_patch_wire_pending_list_encode_calls': 1,
            'gui_patch_wire_pending_list_job_cardinality': 2,
            'gui_patch_wire_quota_empty_frame_encode_calls': 0})
        assert type(fallback) is StatePatch
        ordinary = expect_counts('prep_update_fallback_actual_ordinary_receipt',
            lambda: repository.commit_prep_record_update(fallback), {
                'gui_prep_record_commit_calls': 1,
                'gui_prep_record_commit_owned_receipts': 0,
                'gui_prep_record_commit_ordinary_receipts': 1})
        assert type(ordinary) is StateCommit and repository.current_commit(ordinary)
        assert not repository.current_commit(receipt)

        proof, rows = inputs(5)
        digest = repository._record_specs[path[1]]['entries'][1][1]
        epoch = repository._record_epochs[digest]
        # The actual bound must decline inconsistent private cost metadata;
        # restore the fixture metadata before any commit or record readback.
        repository._record_epochs[digest] = (*epoch[:5], epoch[2] - 1)
        try:
            uncertain = expect_counts('prep_update_uncertain_cost_actual_eager', lambda: prepare(proof, rows), {
                'gui_prep_wire_bound_uncertain_returns': 1,
                'gui_prep_record_prepare_capsules': 0,
                'gui_prep_record_prepare_ordinary_fallbacks': 1,
                'gui_record_list_prepare_calls': 1,
                'gui_patch_wire_pending_list_encode_calls': 1})
        finally:
            repository._record_epochs[digest] = epoch
        assert type(uncertain) is StatePatch
        assert type(repository.commit_prep_record_update(uncertain)) is StateCommit

        proof, rows = inputs(6)
        lost = prepare(proof, rows)
        repository._clear_compiled_record_patches()
        expect_counts('prep_update_lost_capsule_refuses', lambda: repository.commit_prep_record_update(lost), {
            'gui_prep_record_commit_calls': 1,
            'gui_prep_record_commit_raised_calls': 1,
            'gui_prep_record_commit_owned_receipts': 0,
            'gui_prep_record_commit_ordinary_receipts': 0,
            'gui_compiled_record_clear_calls': 1}, StateChangedError)
        assert read_state(repository.path)['settings'][path[1]][0]['value'] == 5

        def collect_update():
            enabled = gc.isenabled()
            gc.disable()
            try:
                abandoned = prepare(proof, rows)
                reference = weakref.ref(abandoned)
                holder = [abandoned]
                holder.append(holder)
                del holder, abandoned
                assert reference() is not None
                gc.collect()
                return (reference() is None and not repository._prep_record_updates
                        and not repository._compiled_record_patches)
            finally:
                if enabled:
                    gc.enable()

        assert expect_counts('prep_update_gc_retires_capsule', collect_update, {
            'gui_prep_record_prepare_capsules': 1,
            'gui_prep_record_commit_calls': 0}) is True

        retiring = expect_counts('prep_update_retirement_no_selected_codec', lambda: prepare(proof, rows[1:]), {
            'gui_prep_record_prepare_capsules': 1,
            'gui_record_selected_json_encode_calls': 0,
            'gui_record_selected_json_parse_calls': 0,
            'gui_patch_wire_quota_empty_frame_encode_calls': 1,
            'gui_patch_wire_pending_list_encode_calls': 0})
        assert type(repository.commit_prep_record_update(retiring)) is PrepRecordCommit
        assert read_state(repository.path)['settings'][path[1]] == [{'id': 'keep', 'value': 2}]
        proof, _rows = inputs(7, changed='keep')
        last = expect_counts('prep_update_last_retirement_no_selected_codec',
            lambda: prepare(proof, [], changed='keep'), {
                'gui_prep_record_prepare_capsules': 1,
                'gui_record_selected_json_encode_calls': 0,
                'gui_record_selected_json_parse_calls': 0,
                'gui_patch_wire_quota_empty_frame_encode_calls': 1,
                'gui_patch_wire_pending_list_encode_calls': 0})
        empty_receipt = expect_counts('prep_update_empty_result_owned_receipt',
            lambda: repository.commit_prep_record_update(last), {
                'gui_prep_record_commit_owned_receipts': 1,
                'gui_prep_record_commit_ordinary_receipts': 0})
        assert repository.current_commit(empty_receipt)
        assert read_state(repository.path)['settings'][path[1]] == []
        assert not repository._prep_record_updates and not repository._compiled_record_patches


def calibrate_counters(metrics, fixture, app):
    """Tiny semantic calibration only; creates no GUI/native prep witness."""
    from contextlib import ExitStack
    from PySide6.QtCore import QThread
    from desktop.player import WaveformBar
    from soundbox import prep_edits as prep, rekordbox_grid as grid, mutation_domain, prep_grid_admission
    from soundbox import state_repository
    from soundbox.rekordbox_write import WriteProofError
    from soundbox.state_io import StateChangedError

    rows = [[1, 39, 128.0], [2, 508, 128.0], [3, 977, 128.0]]
    job = {**fixture.jobs[0], 'grid': rows}
    tools_before = tuple(sys.monitoring.get_tool(identity) for identity in (3, 4))
    results = {}
    with ExitStack() as stack:
        metrics.install(stack, prep, grid, WaveformBar)
        metrics.phase = 'calibration'
        metrics.active = True

        def expect(name, key, action, count, refused=None):
            before = metrics.counts[key]
            try:
                action()
            except Exception as error:
                if refused is None or not isinstance(error, refused):
                    raise
            else:
                assert refused is None, 'Malformed calibration unexpectedly succeeded'
            found = metrics.counts[key] - before
            assert found == count, (name, found, count)
            results[name] = found

        def expect_counts(name, action, expected, refused=None):
            before = {key: metrics.counts[key] for key in expected}
            result = None
            try:
                result = action()
            except Exception as error:
                if refused is None or not isinstance(error, refused):
                    raise
            else:
                assert refused is None, 'Malformed calibration unexpectedly succeeded'
            actual = {key: metrics.counts[key] - before[key] for key in expected}
            assert actual == expected, (name, actual, expected)
            results[name] = actual
            return result

        expect('prep_valid', 'gui_loop_validate', lambda: prep.validate([job]), 3)
        expect('prep_refused', 'gui_loop_validate',
            lambda: prep.validate([{**job, 'grid': [[0, 39, 128.0]]}]), 1, ValueError)
        beats = tuple(grid.Beat(row[0], 12800, row[1]) for row in rows)
        expect('native_valid', 'gui_loop__validated', lambda: grid._validated(beats), 3)
        expect('native_refused', 'gui_loop__validated',
            lambda: grid._validated((grid.Beat(0, 12800, 39),)), 1, WriteProofError)
        wave = WaveformBar()
        try:
            expect('wave_valid', 'gui_loop_WaveformBar.set_grid', lambda: wave.set_grid(rows), 3)
            expect('wave_short_row', 'gui_loop_WaveformBar.set_grid', lambda: wave.set_grid([[]]), 1)
            assert wave._beat_times == []
        finally:
            wave.close()
            wave.deleteLater()
        expect('observe_rows', 'gui_mutation_domain._build_row_materializations',
            lambda: mutation_domain.observe(rows), 3)
        observed = mutation_domain.observe(rows)
        expect('freeze_rows', 'gui_mutation_domain._freeze_row_materializations', observed.frozen_snapshot, 3)
        expect('observed_plain_rows', 'gui_mutation_domain._plain_row_materializations', lambda: deepcopy(observed), 3)
        expect('admission_plain_rows', 'gui_prep_grid_admission._plain_row_materializations',
            lambda: prep_grid_admission._plain(observed.frozen_snapshot()), 3)
        expect('fulljob_hash_rows', 'gui_dict_grid_hash_rows_submitted', lambda: prep.digest(job), 3)
        expect('body_hash_rows', 'gui_admission_body_hash_rows_submitted',
            lambda: prep_grid_admission._body_digest(job), 3)
        assert expect_counts('expected_body_fact_scalar_hit',
            lambda: _expected_body_counter_calibration(True), {
                'gui_expected_body_fact_hits': 1,
                'gui_expected_body_fact_fallbacks': 0,
                'gui_admission_body_hash_rows_submitted': 0}) == 'calibration fact'
        assert expect_counts('expected_body_fact_scalar_fallback',
            lambda: _expected_body_counter_calibration(False), {
                'gui_expected_body_fact_hits': 0,
                'gui_expected_body_fact_fallbacks': 1,
                'gui_admission_body_hash_rows_submitted': 0}) == 'calibration fallback'
        expect('component_hash_rows', 'gui_admission_component_hash_rows_submitted',
            lambda: prep_grid_admission._component_digest(job, 'grid'), 3)
        expect('repository_compare_rows', 'gui_state_repository._same_json_row_visits',
            lambda: state_repository._same_json(rows, deepcopy(rows)), 3)
        frozen = observed.frozen_snapshot()
        from soundbox import grid_edit_intents
        expect('frozen_validation_rows', 'gui_grid_edit_intents._require_frozen_row_visits',
            lambda: grid_edit_intents._require_frozen(frozen), 3)

        expect_counts('immutable_row_return', lambda: mutation_domain._freeze(frozen[0], {}), {
            'gui_mutation_domain._freeze_row_materializations': 0,
            'gui_mutation_domain._freeze_row_immutable_hits': 1})
        expect_counts('observed_owner_return', lambda: mutation_domain.observe(observed[0]), {
            'gui_mutation_domain._build_row_materializations': 0,
            'gui_mutation_domain._build_row_observed_owner_hits': 1})
        shared_row = [1, 39, 128.0]
        shared = expect_counts('observed_memo_alias', lambda: mutation_domain.observe([shared_row, shared_row]), {
            'gui_mutation_domain._build_row_materializations': 1,
            'gui_mutation_domain._build_row_memo_hits': 1})
        assert shared[0] is shared[1]
        shared_frozen = expect_counts('frozen_memo_alias', shared.frozen_snapshot, {
            'gui_mutation_domain._freeze_row_materializations': 1,
            'gui_mutation_domain._freeze_row_memo_hits': 1})
        assert shared_frozen[0] is shared_frozen[1]
        shared_plain = expect_counts('plain_memo_alias', shared.snapshot, {
            'gui_mutation_domain._plain_row_materializations': 1,
            'gui_mutation_domain._plain_row_memo_hits': 1})
        assert shared_plain[0] is shared_plain[1]
        primed_row = mutation_domain.observe([1, 39, 128.0])
        primed_row_frozen = primed_row.frozen_snapshot()
        returned = expect_counts('cached_row_return', lambda: mutation_domain._freeze(primed_row, {}), {
            'gui_mutation_domain._freeze_row_materializations': 0,
            'gui_mutation_domain._freeze_row_cached_hits': 1,
            'gui_cached_freeze_container_pair_visits': 1,
            'gui_cached_freeze_candidates': 1,
            'gui_cached_freeze_successes': 1,
            'gui_cached_freeze_returned_memo_bindings': 1})
        assert returned is primed_row_frozen
        cached_child = mutation_domain.observe(rows)
        child_frozen = cached_child.frozen_snapshot()
        parent = mutation_domain.observe({'rows': cached_child})
        cached_parent = expect_counts('primed_child_reuse', parent.frozen_snapshot, {
            'gui_mutation_domain._freeze_row_materializations': 0,
            'gui_cached_freeze_container_pair_visits': 4,
            'gui_cached_freeze_candidates': 1,
            'gui_cached_freeze_successes': 1,
            'gui_cached_freeze_conflicts': 0,
            'gui_cached_freeze_returned_memo_bindings': 4})
        assert cached_parent['rows'] is child_frozen
        conflict_child = mutation_domain.observe({'row': [1, 39, 128.0]})
        conflict_cached = conflict_child.frozen_snapshot()
        conflict_parent = mutation_domain.observe([])
        conflict_parent.append(conflict_child['row'])
        conflict_parent.append(conflict_child)
        conflict_result = expect_counts('cached_alias_conflict_fallback', conflict_parent.frozen_snapshot, {
            'gui_mutation_domain._freeze_row_materializations': 1,
            'gui_mutation_domain._freeze_row_memo_hits': 1,
            'gui_cached_freeze_container_pair_visits': 2,
            'gui_cached_freeze_candidates': 1,
            'gui_cached_freeze_successes': 0,
            'gui_cached_freeze_conflicts': 1,
            'gui_cached_freeze_returned_memo_bindings': 0})
        assert conflict_result[0] is conflict_result[1]['row']
        assert conflict_result[0] is not conflict_cached['row']
        cached_child[0][1] = 40
        mutated = expect_counts('changed_child_miss_detaches', parent.frozen_snapshot, {
            'gui_mutation_domain._freeze_row_materializations': 3,
            'gui_cached_freeze_candidates': 0})
        assert child_frozen[0][1] == 39 and mutated['rows'][0][1] == 40
        assert mutated['rows'] is not child_frozen
        expect('observed_refused_row', 'gui_mutation_domain._build_row_raised_calls',
            lambda: mutation_domain.observe([1, 39, float('nan')]), 1, ValueError)

        private_rows = expect_counts('private_plain_rows', lambda: mutation_domain.freeze_private_json(rows), {
            'gui_private_json_freeze_calls': 1,
            'gui_private_json_freeze_successes': 1,
            'gui_private_json_container_visits': 4,
            'gui_private_json_visited_alias_hits': 0,
            'gui_mutation_domain._build_row_materializations': 0,
            'gui_mutation_domain._freeze_row_materializations': 3})
        assert private_rows == rows
        private_shared_row = [1, 39, 128.0]
        private_alias = expect_counts('private_plain_alias',
            lambda: mutation_domain.freeze_private_json([private_shared_row, private_shared_row]), {
                'gui_private_json_container_visits': 3,
                'gui_private_json_visited_alias_hits': 1,
                'gui_mutation_domain._freeze_row_materializations': 1,
                'gui_mutation_domain._freeze_row_memo_hits': 1})
        assert private_alias[0] is private_alias[1]
        private_distinct = expect_counts('private_plain_distinct',
            lambda: mutation_domain.freeze_private_json([[1, 39, 128.0], [1, 39, 128.0]]), {
                'gui_private_json_container_visits': 3,
                'gui_private_json_visited_alias_hits': 0,
                'gui_mutation_domain._freeze_row_materializations': 2,
                'gui_mutation_domain._freeze_row_memo_hits': 0})
        assert private_distinct[0] is not private_distinct[1]
        cycle = []
        cycle.append(cycle)
        expect_counts('private_cycle_refusal', lambda: mutation_domain.freeze_private_json(cycle), {
            'gui_private_json_container_visits': 2,
            'gui_private_json_cycle_refusals': 1,
            'gui_private_json_validator_raised_invocations': 2,
            'gui_private_json_freeze_refusals': 1,
            'gui_mutation_domain._freeze_row_materializations': 0}, ValueError)

        class NonPlainList(list):
            pass

        for name, value, containers in (
            ('nan', float('nan'), 0), ('infinity', float('inf'), 0),
            ('negative_infinity', float('-inf'), 0), ('bytes', b'not JSON', 0),
            ('tuple', (1, 39, 128.0), 0), ('object', object(), 0),
            ('nonplain_list', NonPlainList([1, 39, 128.0]), 0),
            ('nonstring_key', {1: 'not a text key'}, 1),
            ('frozen', private_rows, 0), ('observed', observed, 0),
        ):
            expect_counts('private_refuses_' + name,
                lambda value=value: mutation_domain.freeze_private_json(value), {
                    'gui_private_json_container_visits': containers,
                    'gui_private_json_freeze_refusals': 1,
                    'gui_mutation_domain._freeze_row_materializations': 0}, ValueError)
        imported_alias = expect_counts('private_imported_alias_observed',
            lambda: prep_grid_admission.freeze_private_json({'rows': rows}), {
                'gui_private_json_freeze_calls': 1,
                'gui_private_json_container_visits': 5,
                'gui_mutation_domain._freeze_row_materializations': 3})
        assert imported_alias['rows'] == rows
        legacy_projection = expect_counts('legacy_projection_handles_frozen_input',
            lambda: prep_grid_admission._frozen(private_rows), {
                'gui_mutation_domain._build_row_materializations': 3,
                'gui_mutation_domain._freeze_row_materializations': 3})
        assert legacy_projection == private_rows
        unchanged = expect_counts('zero_shift_full_scan',
            lambda: prep_grid_admission._zero_shift_noop(private_rows), {
                'gui_zero_shift_eligibility_calls': 1,
                'gui_zero_shift_eligibility_row_visits': 3,
                'gui_zero_shift_eligibility_true': 1,
                'gui_mutation_domain._freeze_row_materializations': 0})
        assert unchanged is True
        fractional = mutation_domain.freeze_private_json([[1, 39, 128.123], [2, 508, 128.0], [3, 977, 128.0]])
        normalized = expect_counts('zero_shift_fractional_false_keeps_scanning',
            lambda: prep_grid_admission._zero_shift_noop(fractional), {
                'gui_zero_shift_eligibility_row_visits': 3,
                'gui_zero_shift_eligibility_false': 1})
        assert normalized is False
        discontinuous = mutation_domain.freeze_private_json([[1, 39, 128.123], [1, 508, 128.0], [3, 977, 128.0]])
        expect_counts('zero_shift_bad_later_continuity_prefix',
            lambda: prep_grid_admission._zero_shift_noop(discontinuous), {
                'gui_zero_shift_eligibility_row_visits': 2,
                'gui_zero_shift_eligibility_raised_calls': 1,
                'gui_zero_shift_eligibility_false': 0}, WriteProofError)

        checked_rows, alias_free = expect_counts('companion_plain_alias_free',
            lambda: mutation_domain.freeze_private_json_with_alias_check(rows), {
                'gui_private_json_alias_check_calls': 1,
                'gui_private_json_alias_check_alias_free_returns': 1,
                'gui_private_json_alias_check_aliased_returns': 0,
                'gui_private_json_freeze_calls': 0,
                'gui_private_json_container_visits': 4,
                'gui_mutation_domain._freeze_row_materializations': 3})
        assert alias_free is True and checked_rows == rows
        alias_child = [1, 39, 128.0]
        checked_alias, alias_free = expect_counts('companion_imported_alias_aliased_success',
            lambda: prep_grid_admission.freeze_private_json_with_alias_check([alias_child, alias_child]), {
                'gui_private_json_alias_check_calls': 1,
                'gui_private_json_alias_check_alias_free_returns': 0,
                'gui_private_json_alias_check_aliased_returns': 1,
                'gui_private_json_alias_check_refusals': 0,
                'gui_private_json_freeze_calls': 0,
                'gui_private_json_container_visits': 3,
                'gui_private_json_visited_alias_hits': 1,
                'gui_mutation_domain._freeze_row_materializations': 1,
                'gui_mutation_domain._freeze_row_memo_hits': 1})
        assert alias_free is False and checked_alias[0] is checked_alias[1]
        checked_distinct, alias_free = expect_counts('companion_equal_distinct_alias_free',
            lambda: mutation_domain.freeze_private_json_with_alias_check([[1, 39, 128.0], [1, 39, 128.0]]), {
                'gui_private_json_alias_check_alias_free_returns': 1,
                'gui_private_json_alias_check_aliased_returns': 0,
                'gui_private_json_visited_alias_hits': 0,
                'gui_mutation_domain._freeze_row_materializations': 2})
        assert alias_free is True and checked_distinct[0] is not checked_distinct[1]
        expect_counts('companion_late_invalid_after_alias',
            lambda: mutation_domain.freeze_private_json_with_alias_check([alias_child, alias_child, float('nan')]), {
                'gui_private_json_alias_check_refusals': 1,
                'gui_private_json_alias_check_aliased_returns': 0,
                'gui_private_json_visited_alias_hits': 1,
                'gui_private_json_container_visits': 3,
                'gui_mutation_domain._freeze_row_materializations': 0}, ValueError)
        expect_counts('companion_cycle_refusal',
            lambda: mutation_domain.freeze_private_json_with_alias_check(cycle), {
                'gui_private_json_alias_check_refusals': 1,
                'gui_private_json_cycle_refusals': 1,
                'gui_private_json_visited_alias_hits': 0,
                'gui_private_json_container_visits': 2,
                'gui_mutation_domain._freeze_row_materializations': 0}, ValueError)
        expect_counts('companion_frozen_ineligible',
            lambda: mutation_domain.freeze_private_json_with_alias_check(private_rows), {
                'gui_private_json_alias_check_refusals': 1,
                'gui_private_json_freeze_calls': 0,
                'gui_private_json_container_visits': 0,
                'gui_mutation_domain._freeze_row_materializations': 0}, ValueError)
        state_error = StateChangedError('Generated calibration owner changed')

        def changed_owner(*_args):
            raise state_error

        def unchanged_state_error():
            try:
                prep_grid_admission.freeze_private_json_with_alias_check(rows)
            except StateChangedError as error:
                assert error is state_error
                raise
        # Counter classification must preserve a non-data error exactly. The
        # private API's actual original function still runs; only its validator
        # dependency supplies this bounded synthetic fault.
        with mock.patch.object(mutation_domain, '_validate_private_json', changed_owner):
            expect_counts('companion_preserves_state_error', unchanged_state_error, {
                'gui_private_json_alias_check_other_raised_calls': 1,
                'gui_private_json_alias_check_refusals': 0,
                'gui_private_json_freeze_calls': 0}, StateChangedError)

        class CalibrationThread(QThread):
            error = None

            def run(self):
                try:
                    grid._validated(beats)
                    observed = mutation_domain.observe(rows)
                    observed.frozen_snapshot()
                    parent = mutation_domain.observe({'rows': observed})
                    parent.frozen_snapshot()
                    private, alias_free = mutation_domain.freeze_private_json_with_alias_check(rows)
                    assert alias_free is True
                    assert prep_grid_admission._zero_shift_noop(private) is True
                    assert _expected_body_counter_calibration(True) == 'calibration fact'
                    assert _expected_body_counter_calibration(False) == 'calibration fallback'
                except Exception as error:
                    self.error = error
        worker_before = metrics.counts['worker_loop__validated']
        observed_before = metrics.counts['worker_mutation_domain._build_row_materializations']
        frozen_before = metrics.counts['worker_mutation_domain._freeze_row_materializations']
        pairs_before = metrics.counts['worker_cached_freeze_container_pair_visits']
        private_before = metrics.counts['worker_private_json_container_visits']
        zero_before = metrics.counts['worker_zero_shift_eligibility_row_visits']
        companion_before = metrics.counts['worker_private_json_alias_check_calls']
        alias_free_before = metrics.counts['worker_private_json_alias_check_alias_free_returns']
        public_freeze_before = metrics.counts['worker_private_json_freeze_calls']
        fact_before = metrics.counts['worker_expected_body_fact_hits']
        fallback_before = metrics.counts['worker_expected_body_fact_fallbacks']
        thread = CalibrationThread()
        thread.start()
        assert thread.wait(5000), 'Calibration QThread did not join'
        assert thread.error is None, thread.error
        assert metrics.counts['worker_loop__validated'] - worker_before == 3
        assert metrics.counts['worker_mutation_domain._build_row_materializations'] - observed_before == 3
        assert metrics.counts['worker_mutation_domain._freeze_row_materializations'] - frozen_before == 6
        assert metrics.counts['worker_cached_freeze_container_pair_visits'] - pairs_before == 4
        assert metrics.counts['worker_private_json_container_visits'] - private_before == 4
        assert metrics.counts['worker_zero_shift_eligibility_row_visits'] - zero_before == 3
        assert metrics.counts['worker_private_json_alias_check_calls'] - companion_before == 1
        assert metrics.counts['worker_private_json_alias_check_alias_free_returns'] - alias_free_before == 1
        assert metrics.counts['worker_private_json_freeze_calls'] - public_freeze_before == 0
        assert metrics.counts['worker_expected_body_fact_hits'] - fact_before == 1
        assert metrics.counts['worker_expected_body_fact_fallbacks'] - fallback_before == 1
        results['qthread_expected_body_fact_branches'] = {'hits': 1, 'fallbacks': 1}
        results['qthread_companion_calls'] = 1
        results['qthread_companion_alias_free_returns'] = 1
        results['qthread_public_freeze_calls'] = 0
        results['qthread_private_json_containers'] = 4
        results['qthread_zero_shift_rows'] = 3
        results['qthread_frozen_new_rows'] = 6
        results['qthread_cached_container_pairs'] = 4
        results['qthread_native_rows'] = 3
        results['qthread_observed_rows'] = 3
        thread.deleteLater()
        calibrate_record_patch_counters(metrics, fixture, expect_counts)
        calibrate_live_grid_counters(fixture, expect_counts)
        calibrate_prep_update_counters(fixture, expect_counts)
        metrics.active = False
    app.processEvents()
    assert tuple(sys.monitoring.get_tool(identity) for identity in (3, 4)) == tools_before
    assert all(sys.monitoring.get_local_events(identity, code) == 0
        for identity in (3, 4) if tools_before[identity - 3] is None for code in metrics.lines)
    metrics.counts.clear()
    metrics.by_phase.clear()
    emit(dict(event='counter_calibration', counts=results, tools_released=True,
        manifest=CandidateCounters.COUNTER_MANIFEST))



class DiagnosticProbe:
    """Bounded weak liveness and scalar stage telemetry; never performance proof.

    No DTO/capture/row graph is stored here. Revision nodes stand in for observed
    owner generations; their death does not prove separately retained FrozenList
    data has died. Frozen/slots DTO weakrefs are deliberately not attempted.
    """
    STAGE_TIMING_SCOPE = ('inclusive/nested: bind includes selected_preparation; compose includes owned observer; '
        'stages overlap and must not be summed as missing CPU; diagnostic overhead, not performance')

    def __init__(self):
        self.process = psutil.Process(os.getpid())
        self.main = threading.get_ident()
        self.trial = -1
        self.phase = 'before_reset'
        self.wrappers = []
        self.revisions = []
        self.unsupported = []
        self.max_records = 128

    def rss(self):
        return self.process.memory_info().rss

    def start_trial(self, index):
        self.trial = index
        self.phase = 'reset'

    def track(self, label, value):
        assert len(self.wrappers) < self.max_records, 'Diagnostic wrapper bound exceeded'
        try:
            reference = weakref.ref(value)
        except TypeError:
            self.unsupported.append(dict(trial=self.trial, label=label, type=type(value).__name__))
            return
        self.wrappers.append(dict(trial=self.trial, label=label, identity=id(value), reference=reference))

    def _revision(self, label, value):
        node = value._revision_node
        for item in self.revisions:
            if item['trial'] == self.trial and item['label'] == label and item['reference']() is node:
                return item['generation']
        assert len(self.revisions) < self.max_records, 'Diagnostic revision bound exceeded'
        generation = 1 + sum(item['trial'] == self.trial and item['label'] == label for item in self.revisions)
        self.revisions.append(dict(trial=self.trial, label=label, generation=generation,
            identity=id(node), container_identity=id(value), reference=weakref.ref(node)))
        return generation

    @staticmethod
    def _cache(value):
        cached = vars(value).get('_frozen_cache')
        return dict(cache_identity=id(cached[1]) if cached is not None else None,
                    cache_revision=cached[0] if cached is not None else None)

    def register_owned(self, owned):
        queue_value = owned.queue
        generation = self._revision('queue', queue_value)
        metadata = dict(owned_identity=id(owned), queue_identity=id(queue_value), generation=generation,
            repository_identity=id(owned.repository), queue_revision=queue_value.revision,
            jobs=len(queue_value), **self._cache(queue_value))
        queue_cache = vars(queue_value).get('_frozen_cache')
        # This fixed fixture keeps the selected job at index0 until retirement.
        # Only bounded selected metadata is inspected, never a row/body walk.
        if queue_value and queue_value[0].get('track_id') == '7':
            job = queue_value[0]
            grid = job['grid']
            metadata.update(job_identity=id(job), grid_identity=id(grid), rows=len(grid),
                job_generation=self._revision('selected_job', job),
                grid_generation=self._revision('selected_grid', grid),
                job_cache=self._cache(job), grid_cache=self._cache(grid))
            job_cache = vars(job).get('_frozen_cache')
            metadata['queue_and_job_cache_share_grid'] = (
                queue_cache[1][0]['grid'] is job_cache[1]['grid']
                if queue_cache is not None and job_cache is not None else None)
        unselected_index = 1 if queue_value and queue_value[0].get('track_id') == '7' else 0
        assert len(queue_value) > unselected_index, 'Generated unselected representative disappeared'
        unselected = queue_value[unselected_index]
        assert unselected.get('track_id') == '8', 'Generated unselected representative changed'
        unselected_grid = unselected['grid']
        job_cache = vars(unselected).get('_frozen_cache')
        grid_cache = vars(unselected_grid).get('_frozen_cache')
        cached_job = queue_cache[1][unselected_index] if queue_cache is not None else None
        cached_grid = cached_job['grid'] if cached_job is not None else None
        metadata['representative_unselected'] = dict(track_id=unselected['track_id'], index=unselected_index,
            job_identity=id(unselected), grid_identity=id(unselected_grid), rows=len(unselected_grid),
            job_revision=unselected.revision, grid_revision=unselected_grid.revision,
            job_generation=self._revision('unselected_job', unselected),
            grid_generation=self._revision('unselected_grid', unselected_grid),
            job_cache=self._cache(unselected), grid_cache=self._cache(unselected_grid),
            root_cached_job_identity=id(cached_job) if cached_job is not None else None,
            root_cached_grid_identity=id(cached_grid) if cached_grid is not None else None,
            root_cached_job_is_job_cache=cached_job is job_cache[1]
                if cached_job is not None and job_cache is not None else None,
            root_cached_grid_is_job_cached_grid=cached_grid is job_cache[1]['grid']
                if cached_grid is not None and job_cache is not None else None,
            root_cached_grid_is_grid_cache=cached_grid is grid_cache[1]
                if cached_grid is not None and grid_cache is not None else None)
        self.emit('owned_generation', **metadata)

    def register_selection(self, selection):
        self.register_owned(selection.capture.owned)
        self.emit('selected_relationships', observed_job_identity=id(selection.observed_job),
            observed_grid_identity=id(selection.observed_job['grid']), frozen_job_identity=id(selection.frozen_job),
            frozen_rows_identity=id(selection.rows), rows=selection.row_count,
            witness_job_is_frozen_job=selection.witness.job is selection.frozen_job,
            witness_rows_is_frozen_rows=selection.witness.rows is selection.rows,
            job_cache=self._cache(selection.observed_job), grid_cache=self._cache(selection.observed_job['grid']))

    def emit(self, event, **scalars):
        scalars.setdefault('at', time.perf_counter())
        emit(dict(event='diagnostic_' + event, diagnostic=True, trial=self.trial, phase=self.phase,
            thread='gui' if threading.get_ident() == self.main else 'worker', **scalars))

    def invoke(self, stage, action, *args, **kwargs):
        self.emit('stage_enter', stage=stage, at=time.perf_counter(), rss_bytes=self.rss(),
            timing_scope=self.STAGE_TIMING_SCOPE)
        started, cpu = time.perf_counter(), time.thread_time()
        outcome = 'raised'
        try:
            result = action(*args, **kwargs)
            outcome = 'returned'
            return result
        finally:
            wall, elapsed_cpu = time.perf_counter() - started, time.thread_time() - cpu
            self.emit('stage_exit', stage=stage, at=time.perf_counter(), wall_ms=wall * 1000,
                cpu_ms=elapsed_cpu * 1000, rss_bytes=self.rss(), outcome=outcome,
                timing_scope=self.STAGE_TIMING_SCOPE)

    def checkpoint(self, phase, *, backend_history=None):
        from shiboken6 import isValid
        self.phase = phase
        wrappers = []
        for item in self.wrappers:
            value = item['reference']()
            valid = None
            if value is not None and item['label'] != 'repository':
                valid = isValid(value)
            wrappers.append(dict(trial=item['trial'], label=item['label'], identity=item['identity'],
                python_alive=value is not None, qt_valid=valid))
        revisions = [dict(trial=item['trial'], label=item['label'], generation=item['generation'],
            identity=item['identity'], container_identity=item['container_identity'],
            alive=item['reference']() is not None) for item in self.revisions]
        generation_counts = {}
        for item in revisions:
            key = str(item['trial']) + ':' + item['label']
            count = generation_counts.setdefault(key, dict(observed=0, alive=0))
            count['observed'] += 1
            count['alive'] += item['alive']
        self.emit('checkpoint', rss_bytes=self.rss(), wrappers=wrappers, revisions=revisions,
            generation_counts=generation_counts,
            weakref_unsupported=list(self.unsupported), backend_history=backend_history,
            intentional_roots='fixture always; current child-local repository until next reset; no DTOs stored here',
            limitation='revision liveness does not account for standalone frozen payloads or allocator arenas')

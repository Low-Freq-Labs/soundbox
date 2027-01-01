"""Cold desktop and generated encrypted source for keyboard prep journeys."""
from contextlib import closing, ExitStack
from hashlib import sha256
import time
from unittest.mock import patch

from soundbox import libcache, metadata_cleanup_policy, native_permission_catalog, prep_edits
from soundbox import rekordbox_db, rekordbox_grid, rekordbox_tags, source_truth
from soundbox.rekordbox_cue_store import CueLibraryAuthority
from soundbox.rekordbox_grid_store import GridLibraryAuthority
from soundbox.rekordbox_write import _connect
from soundbox.state_repository import StateRepository
from tests.support.native_fixture_reader import fixture_readers


def seed(root, *, navigation=False):
    from desktop.keyboard import Keymap
    from tests.test_metadata_batch import generated_source
    from tests.test_grid_tempo_roundtrip import native_ext
    from tests.test_rekordbox_grid import primary, container
    from tests.test_pcm_endpoint import wave_bytes

    data = root / 'app'
    source = root / 'source/master.db'
    tracks = [('1', 100, 400, 44100), ('2', 225, 500, 48000)]
    if navigation:
        tracks.append(('3', 350, 600, 32000))
    schema = generated_source(source.parent, len(tracks))
    paths = []
    with closing(_connect(source)) as conn:
        if navigation:
            columns = [row[1] for row in conn.execute('PRAGMA table_info(djmdCue)')]
            cue = dict(zip(columns, conn.execute('SELECT * FROM djmdCue').fetchone(), strict=True))
        conn.execute('DELETE FROM djmdCue')
        conn.execute('DELETE FROM contentCue')
        for tid, start, spacing, rate in tracks:
            uid = conn.execute('SELECT UUID FROM djmdContent WHERE ID=?', (tid,)).fetchone()[0]
            relative = f'/PIONEER/USBANLZ/{uid[:3]}/{uid[3:]}/ANLZ0000.DAT'
            dat = source.parent / 'share' / relative[1:]
            dat.parent.mkdir(parents=True)
            bpm = 6_000_000 // spacing
            # The binary writer fixtures also carry deliberately opaque tags.
            # Keep only the actual grid and waveform sections for live parsing.
            beats = [rekordbox_grid.Beat(i % 4 + 1, bpm, ms)
                     for i, ms in enumerate(range(start, 31000, spacing))]
            grid = rekordbox_grid.AnalysisImage.parse(primary(beats))
            ext = rekordbox_grid.AnalysisImage.parse(native_ext())
            dat.write_bytes(container(grid.section(b'PQTZ').raw))
            dat.with_suffix('.EXT').write_bytes(container(
                ext.section(b'PQT2').raw, ext.section(b'PWV3').raw))
            audio = root / f'Generated {tid}.wav'
            pcm = bytearray(wave_bytes(31 * rate, rate, bits=16))
            if navigation:
                # One stereo impulse at a different second on each muted track.
                offset = 44 + 4 * rate * int(tid)
                pcm[offset:offset + 4] = bytes.fromhex('00400040')
                cue.update(ID=tid, UUID=f'12345678-0000-4000-8000-{int(tid):012d}',
                           ContentID=tid, ContentUUID=uid, InMsec=1000 * int(tid))
                conn.execute('INSERT INTO djmdCue VALUES (' + ','.join('?' for _ in cue) + ')',
                             tuple(cue.values()))
            audio.write_bytes(pcm)
            conn.execute('UPDATE djmdContent SET FolderPath=?,FileNameL=?,FileSize=?,Length=31,'
                         'BPM=?,AnalysisDataPath=?,AnalysisUpdated=?,CueUpdated=? WHERE ID=?',
                         (str(audio), audio.name, audio.stat().st_size, bpm, relative, '2', '0', tid))
            paths.append((audio, dat))
    with fixture_readers(root, source):
        library = rekordbox_db.load_live(source)
    keys = Keymap()
    for action, key in [('browser.load', 'F5'), ('grid.right', 'F6'), ('transport.forward', 'F7')]:
        keys.assign(action, key)
    settings = metadata_cleanup_policy.with_choice({
        'rekordbox_db_path': str(source), 'keyboard': keys.dump(), 'quantize': True,
        'beat_jump_mode': '16 BARS', 'waveform_zoom': 92., 'auto_artwork': False,
        prep_edits.KEY: []}, library, 'original')
    StateRepository(data / 'library.json').save(
        source_truth.stage_scope({'settings': settings}, library, bootstrap=True))
    libcache.dump(library, data / 'libcache.json')
    for kind, authority, filename in (
            ('grid', GridLibraryAuthority, 'rekordbox-grid-authority.json'),
            ('cues', CueLibraryAuthority, 'rekordbox-cue-authority.json')):
        grant = authority(str(source), library.source_library_id, schema, True)
        (data / filename).write_bytes(native_permission_catalog.encode_authority(kind, grant))
    return paths


def untouched(root, paths):
    with closing(_connect(root / 'source/master.db', readonly=True)) as conn:
        rows = [conn.execute(f'SELECT * FROM {table} WHERE {key}<>? ORDER BY rowid', ('1',)).fetchall()
                for table, key in [('djmdContent','ID'), ('djmdCue','ContentID'),
                                   ('contentCue','ContentID'), ('contentFile','ContentID')]]
    files = [audio for audio, _ in paths]
    for _, dat in paths[1:]:
        files.extend((dat, dat.with_suffix('.EXT')))
    return rows, [sha256(p.read_bytes()).digest() for p in files]


def run(root, scenario=None, *, count=2):
    from PySide6.QtCore import QStandardPaths
    from PySide6.QtWidgets import QApplication
    from desktop.app import MainWindow
    from desktop.startup import Startup
    from soundbox.rekordbox_installations import RekordboxInstallation

    QStandardPaths.setTestModeEnabled(True)
    app = QApplication([])
    source = root / 'source/master.db'
    started = time.monotonic()

    def wait(predicate, phase):
        if not predicate():
            from PySide6.QtCore import QEventLoop, QTimer
            loop = QEventLoop()
            check = QTimer()
            check.timeout.connect(lambda: loop.quit() if predicate() else None)
            check.start(1)
            QTimer.singleShot(12000, loop, loop.quit)
            loop.exec()
            check.stop()
            if not predicate():
                raise AssertionError(f'Timed out at {phase}, startup stopping={startup.stopping}')
        print(phase, time.monotonic() - started, flush=True)

    # The isolated startup intentionally omits automatic refresh. Point its
    # real reader and refresh worker only at the generated source.
    restore = MainWindow._restore_startup_library

    def restore_generated(window):
        restore(window)
        window._start_rekordbox_refresh(source)

    with ExitStack() as stack:
        stack.enter_context(fixture_readers(root, source))
        stack.enter_context(patch('soundbox.mac_process.rekordbox_running', return_value=False))
        for target in ('soundbox.rekordbox_cue_store._closed', 'soundbox.rekordbox_tags._assert_closed',
                       'desktop.prep_controller.assert_rekordbox_closed', 'desktop.app.MainWindow._refresh_devices'):
            stack.enter_context(patch(target))
        for target in ('soundbox.rekordbox_cue_store._installed_version',
                       'soundbox.rekordbox_tags._installed_version', 'soundbox.rekordbox_installations.installed_version'):
            stack.enter_context(patch(target, return_value=rekordbox_tags.NATIVE_VERSION))
        stack.enter_context(patch('soundbox.rekordbox_installations.installed_rekordbox',
            return_value=(RekordboxInstallation(root / 'fixture', rekordbox_tags.NATIVE_VERSION),)))
        stack.enter_context(patch.object(MainWindow, '_restore_startup_library', restore_generated))
        startup = Startup(app, isolated_dir=root / 'app')
        startup.start()
        stack.callback(startup.stop)
        wait(lambda: startup.window is not None and startup.window.isVisible()
             and startup.window.windowHandle().isExposed(), 'exposed')
        w = startup.window
        stack.callback(w.shutdown)
        pb = w.player_bar
        assert pb._playback_available, pb._native_error
        pb.audio.setVolume(0.)
        pb._deck_volume = 0.
        assert pb.quantize_enabled and pb.grid_nudge_ms() == 10 and pb._jump_beats == 64
        assert w.model.rowCount() == count, w.model.rowCount()
        print('first browser', time.monotonic() - started, flush=True)
        result = (scenario or quantized)(w, app, wait)
        assert w.shutdown() is not False and w._shutdown_complete
        return result


def load(w, tid):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    row = next(i for i, r in enumerate(w.model._rows) if r['id'] == tid)
    w.table.selectRow(row)
    QTest.keyClick(w.table, Qt.Key_F5)


def quantized(w, app, wait):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    pb = w.player_bar

    def tap(key):
        QTest.keyClick(w.table, key)

    load(w, '1')
    wait(lambda: pb.current_track() == '1' and pb._waveform_ready
         and not pb._pending_autoplay, 'A ready')
    assert pb.player.position() == 100, (pb.player.position(), pb._beat_grid[:3])
    assert w.grid_edit_buttons[2].isEnabled() and pb.cue_panel.hot_slots[0].isEnabled()
    for step in range(1, 4):
        tap(Qt.Key_F6)
        expected = [ms + 10 * step for ms in range(100, 31000, 400)]
        assert pb._beat_grid == pb.wave._beat_times == expected, (step, pb._beat_grid[:3])
    tap(Qt.Key_1)
    assert pb.cue_panel._cues['hot'][0]['position_ms'] == 130
    tap(Qt.Key_F7)
    assert pb.player.position() == 25700, pb.player.position()
    tap(Qt.Key_2)
    assert pb.cue_panel._cues['hot'][1]['position_ms'] == 25730
    assert [(cue['kind'], cue['slot'], cue['position_ms']) for cue in pb.wave._cues] == [
        ('hot', 0, 130), ('hot', 1, 25730)]
    prep = w.prep_controller
    assert prep.admission_pending
    load(w, '2')
    assert prep.admission_pending
    wait(lambda: pb.current_track() == '2' and pb._waveform_ready
         and not pb._pending_autoplay, 'B ready')
    assert pb._beat_grid[0] == 225 and not pb.wave._cues
    wait(lambda: prep.errors or not (prep.admission_pending or prep.pending or prep.busy), 'settled')
    assert not prep.errors and not prep.admission_error, (prep.errors, prep.admission_error)


def switching(w, app, wait):
    """Hold back B and C deliveries, without changing their actual wave data."""
    from threading import Event
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from desktop.waveform_preparation import WaveformWorker
    from soundbox.rekordbox_grid_store import PilotGridStore

    pb = w.player_bar
    prep = w.prep_controller
    accepted, applied, delayed = [], [], []
    first_read = {}
    release = Event()
    expired = Event()
    saving = Event()
    apply = PilotGridStore.apply
    request = w.grid_controller.request
    run_worker = WaveformWorker.run
    read = WaveformWorker._load_stages
    receive = pb._receive_waveform

    def hold():
        if not release.wait(20):
            expired.set()

    def write(store, edit, **kwargs):
        saving.set()
        hold()
        changed = apply(store, edit, **kwargs)
        applied.append((edit.track_id, edit.operation, edit.value, changed))
        return changed

    def observe(tid, operation, value, **kwargs):
        result = request(tid, operation, value, **kwargs)
        if result:
            accepted.append((tid, operation, value))
        return result

    def stages(worker, *args, **kwargs):
        result = read(worker, *args, **kwargs)
        first_read.setdefault(worker.generation, all(result))
        return result

    def prepare(worker):
        run_worker(worker)
        if worker.track_id in ('2', '3'):
            # Keep the actual worker alive until its queued messages arrive.
            hold()

    def receive_later(worker, callback, path, generation, data):
        if worker.track_id in ('2', '3'):
            delayed.append((worker, callback, path, generation, data))
        else:
            receive(worker, callback, path, generation, data)

    def a_ready():
        return pb.current_track() == '1' and pb._waveform_ready and not pb._pending_autoplay

    def detail(data):
        return sha256(data['_audio_detail']['range_max_mips'][0]).digest()

    def check_current():
        assert a_ready() and pb.is_playing() and pb.audio.volume() == 0
        assert pb.player._source_path == str(w.lib.tracks_by_id['1'].path)
        assert w._selected_track().track_id == '1'
        assert pb._analysis_generation == generation
        assert detail(pb._analysis_parts) == initial
        assert pb._beat_grid == pb.wave._beat_times == expected
        assert pb.cue_panel._cues['hot'][0]['position_ms'] == 1000
        assert [cue['position_ms'] for cue in pb.wave._cues] == [1000]

    with ExitStack() as stack:
        stack.enter_context(patch.object(PilotGridStore, 'apply', write))
        stack.enter_context(patch.object(w.grid_controller, 'request', observe))
        stack.enter_context(patch.object(WaveformWorker, '_load_stages', stages))
        stack.enter_context(patch.object(WaveformWorker, 'run', prepare))
        stack.enter_context(patch.object(pb, '_receive_waveform', receive_later))
        stack.callback(release.set)
        load(w, '1')
        wait(a_ready, 'first A')
        initial = detail(pb._analysis_parts)
        original = pb._analysis_generation
        QTest.keyClick(w.table, Qt.Key_Space)
        wait(pb.is_playing, 'A playing')
        QTest.keyPress(w.table, Qt.Key_F6)
        try:
            wait(lambda: len(accepted) >= 2 and saving.is_set(), 'held nudge repeated')
            QTest.keyPress(w.table, Qt.Key_1)
            try:
                assert Qt.Key_1 in w._keyboard_router.held
                for tid in ('2', '3'):
                    load(w, tid)
                    wait(lambda: any(worker.track_id == tid and data.get('_waveform_complete')
                                     for worker, _, _, _, data in delayed), 'held ' + tid)
                    assert pb.current_track() == tid and not pb._waveform_ready
                    if tid == '2':
                        QTest.keyRelease(w.table, Qt.Key_F6)
                load(w, '1')
                wait(lambda: a_ready() and pb.is_playing(), 'A resumed')
            finally:
                QTest.keyRelease(w.table, Qt.Key_1)
        finally:
            if Qt.Key_F6 in w._keyboard_router.held:
                QTest.keyRelease(w.table, Qt.Key_F6)
        generation = pb._analysis_generation
        assert generation > original and first_read[generation] and not all(first_read.values()), first_read
        assert accepted == [('1', 'shift', 10)] * len(accepted), accepted
        assert not applied and prep.pending
        expected = [ms + 10 * len(accepted) for ms in range(100, 31000, 400)]
        check_current()
        surfaces = {detail(data) for *_, data in delayed if data.get('_waveform_complete')}
        assert len(surfaces) == 2 and initial not in surfaces
        for message in delayed:
            receive(*message)
            check_current()
        frame = pb.player.diagnostic_presented_frame()
        release.set()
        wait(lambda: pb.player.diagnostic_presented_frame() > frame, 'new A advances')
        wait(lambda: prep.errors or not (prep.admission_pending or prep.pending or prep.busy), 'saved')
        assert not prep.errors and not prep.admission_error, (prep.errors, prep.admission_error)
        assert not expired.is_set()
        assert applied == [(*row, True) for row in accepted], applied
        check_current()
        return len(accepted)

"""Explicit candidate P12/P18 harness; authoring is not execution authorization.

Baseline prep_grid_baseline.py remains byte-exact. Candidate trials construct a
FRESH window through ordinary private repository load (not baseline's warm-window
reset). Cold ingress/owned conversion and selected preparation are reported
separately. Their cost is never attributed to a warm-window speed comparison.
No native deck/audio decoding/source SQL/authority/device operation is measured.

--diagnostic uses exactly two counter-off tiny/8 trials with scalar stage/RSS
telemetry and a controlled clear of only the harness deck Mock's call history
after each joined/returned trial. Its timings are never performance evidence.

After independent review, root may authorize --case tiny. Cases 8/16 require a
subsequent explicit decision; 400k is deliberately not an available candidate.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from copy import deepcopy
import gc
import hashlib
from pathlib import Path
import threading
import time
from unittest import mock

from research.prep_grid_probe_support import (
    BASELINE_SHA256, CandidateCounters, DiagnosticProbe, GESTURE_SECONDS, SOURCE_SENTINEL, assemble_fixture,
    backend_factory_mode, calibrate_counters, emit, isolated_main_window, recipe, supervise, validate_child_root,
)


SOURCE_MANIFEST = (
    'research/prep_grid_baseline.py', 'research/prep_grid_candidate.py',
    'research/prep_grid_probe_support.py', 'soundbox/prep_grid_admission.py',
    'soundbox/mutation_domain.py', 'soundbox/grid_edit_intents.py', 'soundbox/prep_edits.py',
    'soundbox/state_repository.py', 'soundbox/prep_record_update.py',
    'desktop/state_commit.py', 'desktop/prep_controller.py',
    'desktop/prep_state.py', 'desktop/app.py', 'desktop/player.py',
    'tests/test_rekordbox_cues.py', 'tests/test_rekordbox_grid.py', 'tests/test_prep_grid_fast_path.py',
)


def source_manifest():
    root = Path(__file__).resolve().parents[1]
    result = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in SOURCE_MANIFEST}
    assert result['research/prep_grid_baseline.py'] == BASELINE_SHA256, 'Reviewed baseline changed'
    return result


def state_signature(queue):
    """Small actual replacement metadata; called on the encoding worker only."""
    return {job['track_id']: dict(id=job['id'], operations=tuple(op['id'] for op in job['operations']),
        prepared=deepcopy(job['prepared']), error=job['error']) for job in queue}


def record_epochs(repository):
    root = repository.path.parent / '.state-records'
    return {path.relative_to(root).as_posix():
        (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        for path in root.rglob('*') if path.is_file() for info in (path.stat(),)}


def epoch_changes(before, after):
    return dict(added=len(after.keys() - before.keys()), removed=len(before.keys() - after.keys()),
        retained_same_epoch=sum(before[name] == after[name] for name in before.keys() & after.keys()),
        replaced_epoch=sum(before[name] != after[name] for name in before.keys() & after.keys()))


def wait_for(app, predicate, started, controller):
    while not predicate():
        assert time.perf_counter() - started < GESTURE_SECONDS, controller.errors
        assert not controller.errors, controller.errors
        app.processEvents()
        time.sleep(.001)


def install_observers(stack, metrics, mark, repository, last_durable, main_thread, diagnostic=None):
    """Observe existing operations; no alternate producer, proof or full decode."""
    from soundbox import prep_edits as prep, prep_grid_admission as admission
    from soundbox.state_repository import StateRepository, StatePatch, StateCommit
    from soundbox.prep_record_update import PrepRecordUpdate, PrepRecordCommit

    signatures = {}
    context = threading.local()
    original_prepare = StateRepository.prepare_patch
    original_record_prepare = StateRepository.prepare_record_list_patch
    original_recipe = StateRepository._compiled_record_recipe
    original_commit = StateRepository.commit_patch
    original_update_prepare = StateRepository.prepare_prep_record_update
    original_update_commit = StateRepository.commit_prep_record_update
    original_load = StateRepository.load
    original_owned = admission.prepare_owned_queue
    original_selection = admission.capture_selection
    original_capture = StateRepository.capture_selected_values
    original_compose = admission.compose_request
    original_bind = admission.bind_publication

    def prepare(target, replacements, removals=(), *, base=None):
        queue = replacements.get(('settings', prep.KEY))
        signature = None
        if target is repository and queue is not None:
            assert threading.get_ident() != main_thread, 'Prep encoding observation moved onto GUI'
            signature = state_signature(queue)
        if diagnostic is not None and target is repository:
            patch = diagnostic.invoke('prepare_patch', original_prepare, target, replacements, removals, base=base)
        else:
            patch = original_prepare(target, replacements, removals, base=base)
        if diagnostic is not None and target is repository:
            diagnostic.emit('patch_base_relationships', patch_identity=id(patch),
                patch_token_identity=id(patch._token), base_identity=id(base) if base is not None else None,
                base_token_identity=id(base._token) if base is not None else None,
                same_base_token=patch._token is base._token if base is not None else None)
        if signature is not None:
            signatures[id(patch)] = signature
            metrics.add('prep_patch_encoded_bytes', len(patch._payload))
        return patch

    def prepare_records(target, path, values, *, changed_id, base):
        signature = None
        nested = getattr(context, 'preparing_update', False)
        if target is repository and path == ('settings', prep.KEY) and not nested:
            assert threading.get_ident() != main_thread, 'Record preparation observation moved onto GUI'
            signature = state_signature(values)
        if diagnostic is not None and target is repository and not nested:
            patch = diagnostic.invoke('prepare_record_list_patch', original_record_prepare,
                target, path, values, changed_id=changed_id, base=base)
        else:
            patch = original_record_prepare(target, path, values, changed_id=changed_id, base=base)
        if signature is not None:
            signatures[id(patch)] = signature
            metrics.add('prep_patch_encoded_bytes', len(patch._payload))
            mark('record_list_prepared', payload_bytes=len(patch._payload),
                original_base_token=patch._token is base._token)
        return patch

    def record_recipe(target, patch):
        result = original_recipe(target, patch)
        if target is repository:
            # Scalar only: never retain or emit the returned private recipe.
            mark('record_recipe_lookup', hit=result is not None)
        return result

    def commit(target, patch, **kwargs):
        if getattr(context, 'committing_update', False):
            return original_commit(target, patch, **kwargs)
        started_cpu = time.thread_time()
        if diagnostic is not None and target is repository:
            result = diagnostic.invoke('commit_patch', original_commit, target, patch, **kwargs)
        else:
            result = original_commit(target, patch, **kwargs)
        if target is repository:
            signature = signatures.pop(id(patch), None)
            if signature is not None:
                last_durable.clear()
                last_durable.update(signature)
            mark('canonical_commit', signature=signature,
                worker_cpu_ms=(time.thread_time() - started_cpu) * 1000)
        return result

    def prepare_update(target, values, *, changed_id, base):
        signature = None
        if target is repository:
            assert threading.get_ident() != main_thread, 'Prep update observation moved onto GUI'
            signature = state_signature(values)
        previous = getattr(context, 'preparing_update', False)
        context.preparing_update = True
        try:
            if diagnostic is not None and target is repository:
                update = diagnostic.invoke('prepare_prep_record_update', original_update_prepare,
                    target, values, changed_id=changed_id, base=base)
            else:
                update = original_update_prepare(target, values, changed_id=changed_id, base=base)
        finally:
            context.preparing_update = previous
        if signature is not None:
            assert type(update) in (PrepRecordUpdate, StatePatch)
            signatures[id(update)] = signature
            if type(update) is StatePatch:
                metrics.add('prep_patch_encoded_bytes', len(update._payload))
                mark('prep_record_prepared', update_type='StatePatch', source='ordinary_fallback',
                    payload_bytes=len(update._payload), original_base_token=update._token is base._token)
            else:
                mark('prep_record_prepared', update_type='PrepRecordUpdate', source='owned_capsule')
        return update

    def commit_update(target, update):
        started_cpu = time.thread_time()
        previous = getattr(context, 'committing_update', False)
        context.committing_update = True
        try:
            if diagnostic is not None and target is repository:
                result = diagnostic.invoke('commit_prep_record_update', original_update_commit, target, update)
            else:
                result = original_update_commit(target, update)
        finally:
            context.committing_update = previous
        if target is repository:
            assert type(result) in (PrepRecordCommit, StateCommit)
            signature = signatures.pop(id(update), None)
            if signature is not None:
                last_durable.clear()
                last_durable.update(signature)
            mark('canonical_commit', signature=signature,
                receipt_type=type(result).__name__,
                source='owned_capsule' if type(result) is PrepRecordCommit else 'ordinary_fallback',
                worker_cpu_ms=(time.thread_time() - started_cpu) * 1000)
        return result

    def load(target):
        started, cpu = time.perf_counter(), time.thread_time()
        try:
            return original_load(target)
        finally:
            if target is repository:
                mark('private_repository_load', wall_ms=(time.perf_counter() - started) * 1000,
                    cpu_ms=(time.thread_time() - cpu) * 1000,
                    worker=threading.get_ident() != main_thread)

    def owned(*args, **kwargs):
        started, cpu = time.perf_counter(), time.thread_time()
        try:
            result = original_owned(*args, **kwargs)
            if diagnostic is not None:
                diagnostic.register_owned(result)
            return result
        finally:
            mark('owned_conversion', phase=metrics.phase, wall_ms=(time.perf_counter() - started) * 1000,
                cpu_ms=(time.thread_time() - cpu) * 1000, worker=threading.get_ident() != main_thread)

    def selection(*args, **kwargs):
        started, cpu = time.perf_counter(), time.thread_time()
        try:
            if diagnostic is None:
                return original_selection(*args, **kwargs)
            result = diagnostic.invoke('selected_preparation', original_selection, *args, **kwargs)
            diagnostic.register_selection(result)
            return result
        finally:
            mark('selected_worker_preparation', phase=metrics.phase,
                wall_ms=(time.perf_counter() - started) * 1000, cpu_ms=(time.thread_time() - cpu) * 1000,
                worker=threading.get_ident() != main_thread)

    def capture(target, paths):
        if diagnostic is None or target is not repository:
            return original_capture(target, paths)
        result = diagnostic.invoke('capture_selected_values', original_capture, target, paths)
        diagnostic.emit('verification_relationships', verification_identity=id(result[0]),
            token_identity=id(result[0]._token), detached_values_identity=id(result[1]),
            repository_identity=id(target))
        return result

    def compose(*args, **kwargs):
        return diagnostic.invoke('compose_request', original_compose, *args, **kwargs)

    def bind(*args, **kwargs):
        result = diagnostic.invoke('bind_publication', original_bind, *args, **kwargs)
        diagnostic.register_owned(result.current.owned)
        return result

    if diagnostic is not None:
        stack.enter_context(mock.patch.object(StateRepository, 'capture_selected_values', capture))
        stack.enter_context(mock.patch.object(admission, 'compose_request', compose))
        stack.enter_context(mock.patch.object(admission, 'bind_publication', bind))

    stack.enter_context(mock.patch.object(StateRepository, 'prepare_patch', prepare))
    stack.enter_context(mock.patch.object(StateRepository, 'prepare_record_list_patch', prepare_records))
    stack.enter_context(mock.patch.object(StateRepository, '_compiled_record_recipe', record_recipe))
    stack.enter_context(mock.patch.object(StateRepository, 'commit_patch', commit))
    stack.enter_context(mock.patch.object(StateRepository, 'prepare_prep_record_update', prepare_update))
    stack.enter_context(mock.patch.object(StateRepository, 'commit_prep_record_update', commit_update))
    stack.enter_context(mock.patch.object(StateRepository, 'load', load))
    stack.enter_context(mock.patch.object(admission, 'prepare_owned_queue', owned))
    stack.enter_context(mock.patch.object(admission, 'capture_selection', selection))


def attach_generated_library(window, fixture):
    """Synthetic source scope only; normal opening still owns load/navigation."""
    from desktop.model import TrackModel
    window.lib = fixture.library
    window.tag_controller.configure(fixture.library, False)
    window.tag_controller.verified = True
    window.tag_controller._recover_pending = lambda *_: None
    window.grid_controller._requires_authority = False
    window.tag_controller._requires_cue_authority = False
    window._rekordbox_source_verified = False
    window.model = TrackModel([window._row_for(track) for track in fixture.library.tracks_by_id.values()])
    window.prep_controller.timer.stop()
    window.prep_controller._native_owner_not_before = time.monotonic() + 3600


def open_generated_track(window, fixture):
    """Map actual-flow adapter: complete inert RAM, then actual started callback.

    This adapter substitutes the physical decoder/deck, never prep admission.
    _open_track reserves its own real load/navigation token and invokes production
    preparation from its started hook. No owned queue or witness is supplied.
    """
    from soundbox import prep_edits
    pb = window.player_bar

    def load(identity, path, **kwargs):
        pb._analysis_generation += 1
        pb._track_id, pb._src_path = identity, str(path)
        pb._dur = fixture.spec['duration'] * 1000
        pb._native_error = ''
        pb._pending_autoplay = False
        pb._live_grid = None
        pb.cue_panel._loaded = True
        job = next(row for row in window.settings[prep_edits.KEY] if row['track_id'] == identity)
        pb._analysis_parts = {'beats': deepcopy(job['grid']), 'provenance': {'grid': 'rekordbox'}}
        pb._bpm = fixture.spec['bpm']
        pb.refresh_live_cues(identity, path, kwargs['cues'])
        kwargs['on_started']()

    with mock.patch.object(pb, 'play_track', side_effect=load):
        assert window._open_track(fixture.library.tracks_by_id['7'], False)


def measure_trial(app, fixture, repository, metrics, structural, index, reset, diagnostic=None):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from desktop.task_owner import TaskOwner
    from desktop.app import MainWindow
    from desktop.player import WaveformBar
    from soundbox import prep_edits as prep, rekordbox_grid as grid, state_records
    from soundbox.providers import Providers
    from soundbox.state_repository import read_state
    from research.prep_grid_probe_support import GeneratedGridStore

    events, previews, last_durable = [], [], {}
    main_thread = threading.get_ident()
    window = None
    timer = None
    counters_at_end = None
    expected_rows = prep.grid_edit(fixture.jobs[0]['grid'], 'shift', 1, fixture.spec['duration'], native=True)

    def mark(event, **values):
        events.append(dict(event=event, at=time.perf_counter(), **values))

    metrics.counts.clear()
    metrics.by_phase.clear()
    with ExitStack() as observers:
        if structural:
            metrics.install(observers, prep, grid, WaveformBar)
        install_observers(observers, metrics, mark, repository, last_durable, main_thread, diagnostic)
        metrics.phase, metrics.active = 'cold_ingress', structural
        try:
            if diagnostic is not None:
                diagnostic.checkpoint('before_construction')
                diagnostic.phase = 'cold_ingress'
            construction_started = time.perf_counter()
            window = MainWindow(providers=Providers('public'), isolated_dir=fixture.root / 'app',
                repository=repository)  # initial_state=None: ordinary private joined load.
            construction_ms = (time.perf_counter() - construction_started) * 1000
            metrics.active = False
            if diagnostic is not None:
                diagnostic.track('window', window)
                diagnostic.track('player', window.player_bar)
                diagnostic.track('wave', window.player_bar.wave)
                diagnostic.track('controller', window.prep_controller)
                diagnostic.checkpoint('after_construction')
            assert window._prep_owned_queue is not None
            assert window.settings[prep.KEY] is window._prep_owned_queue.queue
            assert window.settings[prep.KEY] == fixture.jobs
            cold_events = tuple(events)
            assert any(item['event'] == 'private_repository_load' and item['worker'] for item in cold_events)
            assert any(item['event'] == 'owned_conversion' and item['worker'] for item in cold_events)
            attach_generated_library(window, fixture)
            controller = window.prep_controller
            pb = window.player_bar
            store = GeneratedGridStore(fixture, window, last_durable, mark)
            window.grid_controller._factory = lambda *_: store
            metrics.phase, metrics.active = 'selected_preparation', structural
            if diagnostic is not None:
                diagnostic.phase = 'selected_preparation'
            selected_started = time.perf_counter()
            open_generated_track(window, fixture)
            wait_for(app, lambda: controller.prepared_grid_selection('7') is not None
                     and not controller._grid_capture_tasks.pending,
                     selected_started, controller)
            selected_ms = (time.perf_counter() - selected_started) * 1000
            metrics.active = False
            if diagnostic is not None:
                diagnostic.checkpoint('after_joined_selection')
            selection = controller.prepared_grid_selection('7')
            assert selection.observed_job is window.settings[prep.KEY][0]
            assert selection.rows is selection.frozen_job['grid']
            assert selection.witness.rows is selection.rows
            assert selection.frozen_job == fixture.jobs[0]
            records_before = record_epochs(repository)
            preparation_events = tuple(events)
            events.clear()
            original_run = window.tag_controller.run_prep_job

            def run_prep(work, completed):
                def measured():
                    started, cpu = time.perf_counter(), time.thread_time()
                    try:
                        return work()
                    finally:
                        mark('prep_worker', wall_ms=(time.perf_counter() - started) * 1000,
                            cpu_ms=(time.thread_time() - cpu) * 1000)
                return original_run(measured, completed)
            observers.enter_context(mock.patch.object(window.tag_controller, 'run_prep_job', run_prep))
            original_facade = window._commit_prep_grid

            def commit_prep(request, committed, failed, *, current):
                kind = getattr(request, 'kind', 'shift')
                operation_id = getattr(request, 'operation_id', getattr(request, 'head_id', None))
                mark('prep_submit', kind=kind, operation_id=operation_id)

                def delivered(ack):
                    mark('gui_ack_begin', kind=kind, operation_id=operation_id)
                    result = committed(ack)
                    mark('gui_ack_end', kind=kind, operation_id=operation_id)
                    return result
                return original_facade(request, delivered, failed, current=current)
            observers.enter_context(mock.patch.object(window, '_commit_prep_grid', commit_prep))
            original_refresh = pb.refresh_live_grid

            def refresh(track_id, path, beats, bpm):
                result = original_refresh(track_id, path, beats, bpm)
                if track_id == '7' and str(path) == str(fixture.library.tracks_by_id['7'].path):
                    previews.append(dict(at=time.perf_counter(), rows=pb._analysis_parts['beats'],
                        wave_rows=pb.wave._beats, times=pb.wave._beat_times,
                        generation=pb._analysis_generation, native_result=result,
                        operations=last_durable.get('7', {}).get('operations'), source_applies=len(store.applied)))
                return result
            observers.enter_context(mock.patch.object(pb, 'refresh_live_grid', refresh))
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
            metrics.phase = 'gesture'
            if diagnostic is not None:
                diagnostic.phase = 'gesture'
            emit(dict(event='gesture_begin', structural=structural, trial=index))
            metrics.active = structural
            started = time.perf_counter()
            assert window._edit_grid('shift', 1, track_id='7'), controller.errors
            handler_ms = (time.perf_counter() - started) * 1000
            wait_for(app, lambda: not controller.admission_pending, started, controller)
            operation_ids = tuple(operation['id'] for operation in controller.job('7')['operations'])
            assert len(operation_ids) == 2
            assert operation_ids[0] == fixture.jobs[0]['operations'][0]['id']
            intent = next(event for event in events if event['event'] == 'canonical_commit'
                and event['signature'] is not None
                and event['signature'].get('7', {}).get('operations') == operation_ids
                and event['signature']['7']['prepared'] is None)
            assert previews, 'No actual complete waveform preview'
            first_preview = previews[0]
            assert first_preview['operations'] == operation_ids
            assert first_preview['source_applies'] == 0
            assert first_preview['at'] >= intent['at']
            controller._native_owner_not_before = 0
            controller.pump()
            wait_for(app, lambda: controller.job('7') is None and not controller.busy
                     and not controller.admission_pending, started, controller)
            elapsed_ms = (time.perf_counter() - started) * 1000
            metrics.active = False
            timer.stop()
            heartbeat()
            emit(dict(event='gesture_end', structural=structural, trial=index))
            counters_at_end = metrics.snapshot()
            if diagnostic is not None:
                diagnostic.checkpoint('postgesture_before_oracles')
            # Every whole-grid oracle is after the timed route and counters snapshot.
            assert first_preview['rows'] == expected_rows
            assert first_preview['wave_rows'] == expected_rows
            assert first_preview['times'] == [row[1] for row in expected_rows]
            assert first_preview['generation'] == pb._analysis_generation
            assert pb.wave._beat_times == [row[1] for row in expected_rows]
            native_rows = [[beat.number, beat.time_ms, beat.tempo / 100] for beat in grid.read_grid(store.dat)]
            assert native_rows == expected_rows
            assert store.applied == list(operation_ids)
            saved = read_state(repository.path)
            assert saved['settings'][prep.KEY] == fixture.jobs[1:]
            assert window.settings[prep.KEY] == fixture.jobs[1:]
            assert pb._analysis_parts['beats'] == expected_rows
            assert saved['settings']['analysis_results'] == fixture.records
            for audio, payload in fixture.originals.items():
                assert Path(audio).read_bytes() == payload
            assert fixture.source.read_bytes() == SOURCE_SENTINEL
            records_after = record_epochs(repository)
            record_delta = epoch_changes(records_before, records_after)
            selected_record = hashlib.sha256(state_records.encode(fixture.jobs[0])).hexdigest() + '.json'
            assert len(records_before) == fixture.spec['jobs'] * 2
            assert selected_record in records_before
            assert records_before.keys() - records_after.keys() == {selected_record}
            assert record_delta['added'] == record_delta['replaced_epoch'] == 0
            assert record_delta['removed'] == 1
            assert record_delta['retained_same_epoch'] == len(records_before) - 1
            prep_commits = [event for event in events if event['event'] == 'canonical_commit'
                            and event['signature'] is not None]
            all_commits = [event for event in events if event['event'] == 'canonical_commit']
            update_preparations = [event for event in events if event['event'] == 'prep_record_prepared']
            submits = [event for event in events if event['event'] == 'prep_submit']
            assert len(prep_commits) == 5, len(prep_commits)
            assert len(all_commits) == 5, 'Candidate added canonical work beyond baseline recipe'
            assert len(update_preparations) == 5, 'Actual prep update API did not own every preparation'
            assert sum(event.get('receipt_type') == 'PrepRecordCommit' for event in prep_commits) == 5
            assert sum(event.get('receipt_type') == 'StateCommit' for event in prep_commits) == 0
            assert [event['kind'] for event in submits] == ['shift', 'prepared', 'completed', 'prepared', 'completed']
            assert [event['operation_id'] for event in submits] == [operation_ids[1], operation_ids[0],
                operation_ids[0], operation_ids[1], operation_ids[1]]
            assert len(store.applied) == 2
            assert store.counter['int_1'] == 41
            final_ack = [event for event in events if event['event'] == 'gui_ack_end'][-1]
            outcome = dict(rows_sha256=prep.digest(native_rows), retained_sha256=prep.digest(saved['settings'][prep.KEY]),
                source_counter=store.counter['int_1'], record_epochs=record_delta)
            sample = dict(event='sample', structural=structural, trial=index,
                reset='fresh private-load window per trial; baseline used warm-window reset',
                reset_observation=reset, diagnostic=diagnostic is not None,
                backend_factory_mode=backend_factory_mode(diagnostic is not None),
                timing_scope='diagnostic overhead; not performance evidence' if diagnostic is not None
                    else 'counter-off trials are timing samples; structural timings are not speed evidence',
                window_construction_ms=construction_ms, selected_preparation_ms=selected_ms,
                cold_and_selected_events=preparation_events,
                handler_ms=handler_ms, durable_intent_ms=(intent['at'] - started) * 1000,
                complete_preview_ms=(first_preview['at'] - started) * 1000,
                durable_suffix_ack_ms=elapsed_ms,
                final_canonical_ack_ms=(prep_commits[-1]['at'] - started) * 1000,
                final_gui_ack_ms=(final_ack['at'] - started) * 1000,
                max_gui_gap_ms=max(gaps), p95_gui_gap_ms=sorted(gaps)[min(len(gaps) - 1, int(len(gaps) * .95))],
                canonical_commits=len(all_commits), generated_source_applies=len(store.applied),
                record_list_preparations=sum(event['event'] == 'record_list_prepared' for event in events),
                prep_record_preparations=len(update_preparations),
                owned_capsule_receipts=sum(event.get('receipt_type') == 'PrepRecordCommit' for event in prep_commits),
                ordinary_fallback_receipts=sum(event.get('receipt_type') == 'StateCommit' for event in prep_commits),
                actual_record_recipe_hits=sum(event['event'] == 'record_recipe_lookup' and event['hit'] for event in events),
                actual_record_recipe_fallbacks=sum(event['event'] == 'record_recipe_lookup' and not event['hit'] for event in events),
                patch_encoding='owned path: selected own JSON codec plus actual small quota empty-frame encoding; '
                    'full pending-list wire encoding only when ordinary fallback executes',
                operation_ids=list(operation_ids), applied_operation_ids=list(store.applied),
                generated_prefix_id=fixture.jobs[0]['operations'][0]['id'], gesture_operation_id=operation_ids[-1],
                outcome=outcome, record_epochs=record_delta,
                python_wave_preview=dict(rows=len(first_preview['rows']), times=len(first_preview['times']),
                    rows_sha256=prep.digest(first_preview['rows']), generation=first_preview['generation'],
                    native_upload='unmeasured: inert backend'),
                prep_worker_wall_ms=sum(event['wall_ms'] for event in events if event['event'] == 'prep_worker'),
                prep_worker_cpu_ms=sum(event['cpu_ms'] for event in events if event['event'] == 'prep_worker'),
                canonical_worker_cpu_ms=sum(event['worker_cpu_ms'] for event in all_commits),
                counters=counters_at_end if structural else None)
        finally:
            metrics.phase = 'teardown'
            metrics.active = structural
            if diagnostic is not None:
                diagnostic.phase = 'teardown'
            teardown = time.perf_counter()
            if timer is not None:
                timer.stop()
                timer.deleteLater()
            if window is not None:
                window.shutdown()
                assert all(not owner.pending for owner in window.findChildren(TaskOwner)), 'Unjoined task owner'
                window.close()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
            metrics.active = False
            teardown_ms = (time.perf_counter() - teardown) * 1000
    # ExitStack releases callback closures and monitoring before trial return.
    sample['teardown_join_ms'] = teardown_ms
    sample['counters_including_teardown'] = metrics.snapshot() if structural else None
    emit(sample)
    return outcome


def child(case, directory, token, *, diagnostic=False):
    root = validate_child_root(directory, token)
    from PySide6.QtCore import QCoreApplication, QEvent, QStandardPaths
    from PySide6.QtWidgets import QApplication
    from soundbox.state_repository import StateRepository

    manifest = source_manifest()
    QStandardPaths.setTestModeEnabled(True)
    app = QApplication.instance() or QApplication([])
    metrics = CandidateCounters()
    probe = DiagnosticProbe() if diagnostic else None
    # Guard before any generated fixture or window is constructed.
    originals = {}
    outcomes = []
    with ExitStack() as stack:
        with isolated_main_window(stack, root, originals, diagnostic=diagnostic) as backend_control:
            fixture_started = time.perf_counter()
            fixture = assemble_fixture(root, case)
            originals.update(fixture.originals)
            emit(dict(event='fixture_ready', recipe=recipe(case), diagnostic=diagnostic,
                preparation_ms=(time.perf_counter() - fixture_started) * 1000,
                source_manifest=manifest, counter_manifest=metrics.COUNTER_MANIFEST,
                execution_manifest=dict(backend_factory_mode=backend_factory_mode(diagnostic),
                    diagnostic=diagnostic, reset='fresh window; warm filesystem'),
                physical_audio_bytes=sum(map(len, originals.values())), generated_dat_bytes=len(fixture.dat),
                generated_ext_bytes=len(fixture.ext), source_sql='forbidden', authority='none', playback='forbidden',
                reset='fresh-window each trial, unlike baseline warm-window reset',
                selected_adapter='actual _open_track.started; generated RAM decoder substitution only'))
            if probe is not None:
                probe.checkpoint('fixture_ready')
            if case == 'tiny' and not diagnostic:
                calibrate_counters(metrics, fixture, app)
            trials = ([(False, index) for index in range(2)] if diagnostic else
                [(False, index) for index in range(fixture.spec['timing_trials'])] + [(True, 0)])
            for structural, index in trials:
                if probe is not None:
                    probe.start_trial(index)
                    probe.checkpoint('before_reset', backend_history=len(backend_control.call_args_list))
                reset_started = time.perf_counter()
                repository = StateRepository(root / 'app/library.json')
                if probe is not None:
                    probe.track('repository', repository)
                existing_record_store = repository.path.exists()
                if existing_record_store:
                    # Establish the actual existing manifest/record ownership
                    # before save rotates its ordinary portable backup.
                    repository.load()
                repository.save(fixture.initial_state())  # Canonical BEFORE private MainWindow load.
                reset = dict(wall_ms=(time.perf_counter() - reset_started) * 1000,
                    loaded_existing_record_store=existing_record_store,
                    scope='untimed gesture reset load/save; warm filesystem, not cold OS')
                emit(dict(event='reset_complete', structural=structural, trial=index, **reset))
                if probe is not None:
                    probe.checkpoint('after_reset', backend_history=len(backend_control.call_args_list))
                outcomes.append(measure_trial(app, fixture, repository, metrics, structural, index, reset, probe))
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
                gc.collect()
                if probe is not None:
                    probe.checkpoint('returned_joined_gc_before_history_clear',
                        backend_history=len(backend_control.call_args_list))
                    # Diagnostic controlled release of harness-owned call args ONLY.
                    # Guards/side_effect stay installed; no production cache changes.
                    backend_control.reset_mock(return_value=False, side_effect=False)
                    gc.collect()
                    probe.checkpoint('returned_joined_gc_after_history_clear',
                        backend_history=len(backend_control.call_args_list))
            assert all(value == outcomes[0] for value in outcomes)
            assert all(not path.is_symlink() for path in root.rglob('*'))
            assert manifest == source_manifest(), 'Measured source changed during child'
            emit(dict(event='completed', equal_outcomes=True, recipe=recipe(case), diagnostic=diagnostic,
                source_manifest=manifest,
                execution_manifest=dict(backend_factory_mode=backend_factory_mode(diagnostic),
                    diagnostic=diagnostic, reset='fresh window; warm filesystem'),
                cold_vs_warm='fresh candidate windows; not equivalent warm-reset mechanism',
                native_upload='unmeasured: inert backend',
                eof_scope='generated logical duration/PWV3 only; real audio/native writer unmeasured',
                filesystem_scope='Python audit/protocol isolation, not OS sandbox or native-IO proof',
                counters_scope='named Python row visits/returned materializations, memo/cache hits and hash submissions; '
                    'cached-helper/private-validator generic container visits and binding cardinality are not exact row visits; '
                    'zero-shift eligibility row-prefix visits and companion alias facts are reported separately; '
                    'public freeze and companion counts are actual distinct API calls, not unique work totals; '
                    'actual capsule/ordinary receipt outcomes and selected own JSON counted; '
                    'quota empty-frame/pending-list/generic wire encoding separated, all actual JSON bytes retained; '
                    'ordinary eager fallback wire bytes counted once; no zero JSON-work claim; '
                    'actual expected-body reuse/hash-fallback branch events are not row visits or native authority; '
                    'JSON bytes recorded, overlapping submissions/C iterations/GIL holds/helper primitive pairs uncounted; '
                    'refresh_live_grid supported returned-row identities counted by structural-only observer walk; '
                    'unclassified inputs/rows and outer/shallow row-list copies/_with_live_grid sorted times uncounted; '
                    'full presentation latency remains included, no zero GUI-copy claim',
                timing_scope=('diagnostic stage/RSS/weakref overhead; not performance evidence; public compose attribution '
                    'does not cover indexed factory/private core' if diagnostic
                    else 'instrumented trials never speed evidence; all GUI presentation remains included')))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('tiny', '8', '16'), required=True)
    parser.add_argument('--diagnostic', action='store_true',
        help='Reviewed tiny/8 only: two counter-off diagnostic trials, not performance evidence')
    parser.add_argument('--child', help=argparse.SUPPRESS)
    parser.add_argument('--child-token', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.diagnostic and args.case not in ('tiny', '8'):
        parser.error('--diagnostic supports only tiny/8')
    return (child(args.case, args.child, args.child_token, diagnostic=args.diagnostic) if args.child
        else supervise(args.case, Path(__file__), diagnostic=args.diagnostic))


if __name__ == '__main__':
    raise SystemExit(main())

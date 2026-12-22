"""Deliberately break production guards in a disposable checkout; require detection."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from scripts.test_suites import NATIVE_MODULES

ROOT = Path(__file__).resolve().parents[1]

# These are specific fault models, not a mutation-score or a coverage percentage.
FAULTS = (
    dict(name='stale canonical save admitted', path='soundbox/state_repository.py',
         method='StateRepository._check_revision',
         selector='test_state_patch.StatePatches.test_competing_successful_save_even_noop_invalidates_patch'),
    dict(name='corrupt waveform section accepted', path='soundbox/waveform_sections.py',
         before='hashlib.sha256(unpacked).hexdigest() != row["sha256"]', after='False',
         selector='test_waveform_sections.WaveformSections.test_damaged_or_mismatched_section_never_returns_partial_streams'),
    dict(name='wrong source audio accepted', path='soundbox/source_acquisition.py',
         before='value != contract.sha256', after='False',
         selector='test_source_acquisition.AcquisitionTests.test_expected_digest_never_pairs_old_bytes_with_a_replacement_or_rewrite_epoch'),
    dict(name='duplicate playlist occurrences lost', path='soundbox/library.py',
         before='for key in playlist.effective_keys:', after='for key in dict.fromkeys(playlist.effective_keys):',
         selector='test_export_snapshot.ExportSnapshotTests.test_selected_data_detaches_before_dispatch_and_each_materialization_is_independent'),
    dict(name='replaced native source accepted', path='soundbox/native_source_ownership.py',
         method='NativeSourceOwnership.verify',
         selector='test_native_source_ownership.PhysicalSourceOwnership.test_equal_byte_source_replacement_refuses_owner_and_preserves_both_entities'),
    dict(name='disabled native write permission admitted', path='soundbox/rekordbox_metadata_store.py',
         method='SourceMetadataStore._accepted',
         selector='test_rekordbox_metadata_store.NativeMetadataStore.test_old_other_domain_or_default_off_authority_never_admits_source_connection'),
    dict(name='older ACK consumes a newer draft', path='soundbox/metadata_save.py',
         before="tokens[local].get(editor) == proof['token']", after='True',
         selector='test_metadata_save.CompleteMetadataSave.test_newer_equal_text_gesture_and_unrelated_drafts_survive_older_native_ack'),
    dict(name='second writer admitted on another partition of the same disk', path='soundbox/device_operations.py',
         before='self.physical_devices.get(state.command.target.path, state.command.target.path) == physical',
         after='state.command.target.path == command.target.path',
         selector='test_device_operation_lanes.PhysicalCopyScheduling.test_distinct_partitions_share_the_cached_physical_copy_reservation'),
    dict(name='unrelated import invalidates an active artwork observation', path='soundbox/artwork_identity.py',
         before='self._bindings.update({tid: bindings[tid] for tid in added})', after='self._bindings = bindings',
         selector='test_artwork_observation_view.ArtworkObservationView.test_new_local_import_preserves_final_read_but_cannot_rebind_an_existing_song'),
    dict(name='restored endpoint error blocks the first cue', path='desktop/prep_controller.py',
         before='resume_grid = edits.retryable_grid_endpoint(job)', after='resume_grid = grid and edits.retryable_grid_endpoint(job)',
         selector='test_prep_edit_journeys.NativePrepJourneys.test_restored_tempo_error_then_hot_cue_keyboard_nudge_and_bar_start'),
    dict(name='cue refill outlives a newer seek', path='desktop/player.py',
         before='return resume, audition or self.is_playing() or self._pause_pending',
         after='return resume, self.is_playing() or self._pause_pending',
         selector='test_player_gesture_freshness.PlayerGestureFreshness.test_seek_before_first_preview_poll_stops_refill_and_keeps_new_cue_anchor'),
    dict(name='cancelled iPod export offered to another firmware profile', path='desktop/ipod_exports.py',
         before="and row.get('profile') == writer", after='',
         selector='test_ipod_session_matrix.IpodSessionMatrix.test_dual_cancel_reconnect_sync_and_compare_apple_and_rockbox_occurrences'),
    dict(name='duplicate confirmation restores a song removed during the prompt', path='desktop/app.py',
         before=' or committer.local.projected_playlist(name) != bag:', after=':',
         selector='test_playlist_roundtrip_edges.LocalOccurrenceRemoval.test_duplicate_confirmation_cannot_reinstate_a_removal_awaiting_commit'),
)


def mutated_source(source, fault):
    if 'method' in fault:
        owner, name = fault['method'].split('.')
        tree = ast.parse(source)
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner)
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name)
        lines = source.splitlines(keepends=True)
        indent = ' ' * method.body[0].col_offset
        return ''.join(lines[:method.body[0].lineno-1]) + indent + 'return None\n' + ''.join(lines[method.end_lineno:])
    if source.count(fault['before']) != 1:
        raise ValueError('Fault no longer matches exactly once: ' + fault['name'])
    return source.replace(fault['before'], fault['after'])


def check_detection(report, selector, exit_code):
    """A crash/import error is broken test infrastructure, not a detected regression."""
    return (exit_code == 1 and report.get('scope') == 'focused'
            and report.get('selected') == [selector] and report.get('executed') == [selector]
            and report.get('ran') == 1 and report.get('passed') is False
            and not report.get('skipped') and not report.get('expected_failures')
            and not report.get('errors') and not report.get('unhandled_errors')
            and selector in report.get('failures', []))


def run_faults(directory, *, root=ROOT, baseline_ids):
    """Reuse the complete gate's unmodified controls; never mutate the working tree."""
    rows = []
    directory.mkdir(parents=True, exist_ok=True)
    for fault in FAULTS:
        if fault['selector'] not in baseline_ids:
            raise ValueError('Missing passing fault control: ' + fault['selector'])
    with tempfile.TemporaryDirectory(prefix='soundbox-test-sensitivity-') as area:
        clone = Path(area)
        for name in ('soundbox', 'soundbox_personal', 'desktop', 'tests', 'scripts', 'research', 'profiles', 'assets'):
            shutil.copytree(root / name, clone / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for index, fault in enumerate(FAULTS):
            path = clone / fault['path']
            original = path.read_text()
            path.write_text(mutated_source(original, fault))
            report = clone / 'fault.json'
            log = directory / f'fault-{index+1}.log'
            started = time.monotonic()
            cocoa = fault['selector'].split('.', 1)[0] in NATIVE_MODULES
            try:
                with log.open('w') as output:
                    completed = subprocess.run(
                        [sys.executable, str(clone / 'scripts/check_tests.py'), '--focus', fault['selector'],
                         *(['--cocoa'] if cocoa else []),
                         '--workers', '1', '--report', str(report)], cwd=clone,
                        env={**os.environ, 'PYTHONDONTWRITEBYTECODE':'1', 'QT_QPA_PLATFORM':'cocoa' if cocoa else 'offscreen',
                             'PYTHONPATH':str(clone)}, stdout=output, stderr=subprocess.STDOUT,
                        timeout=60)
                value = json.loads(report.read_text()) if report.exists() else {}
                detected = check_detection(value, fault['selector'], completed.returncode)
                rows.append(dict(name=fault['name'], selector=fault['selector'], detected=detected,
                                 exit_code=completed.returncode, seconds=time.monotonic()-started,
                                 log=str(log), report=value))
            finally:
                path.write_text(original)
            print('Fault check: ' + fault['name'] + (' — caught' if detected else ' — FAILED'), flush=True)
            if not detected:
                raise ValueError('Test did not detect the intended regression: ' + fault['name'] + '; see ' + str(log))
    return rows

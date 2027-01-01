"""Prepare one selected track's complete waveform under its load generation.

PlayerBar owns worker lifetime and GUI publication. This worker owns cache reads,
optional decoding, fenced cache publication and generation-checked native upload.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import threading

from PySide6.QtCore import QThread, Signal

from .analysis_fence import AnalysisWriteFence
from .audio_decode import qt_detail_peaks


def _apply_loaded_grid_contract(
        data: dict, analysis_path: str = "") -> dict:
    """Zero-anchor a legacy fallback when loading its playback metadata.

    File type is irrelevant. A valid relevant Rekordbox grid remains exact;
    any track without one uses SoundBox's fallback with downbeat 1 at 0:00.
    """
    if not data or analysis_path:
        return data
    provenance = dict(data.get("provenance") or {})
    if provenance.get("grid") in {
            "rekordbox", "soundbox-zero-anchor", "soundbox-manual", "soundbox-detected"}:
        return data
    current = list(data.get("beats") or [])
    if not current:
        return data
    try:
        first = int(current[0][1])
    except (IndexError, TypeError, ValueError):
        return data
    if first == 0:
        return data
    beats = []
    for row in current:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        migrated = list(row)
        try:
            migrated[1] = max(0, int(migrated[1]) - first)
        except (TypeError, ValueError):
            continue
        beats.append(migrated)
    if not beats:
        return data
    return {
        **data,
        "beats": beats,
        "provenance": {
            **provenance,
            "grid": "soundbox-zero-anchor",
            "owner": "soundbox",
            "rekordbox_runtime_dependency": False,
        },
    }


class WaveformWorker(QThread):
    """Build or load one canonical SoundBox V5 analysis record."""

    # QVariantMap conversion copies nested lists and discards their immutable
    # prepared identity. Copy mutable metadata once while retaining the exact
    # immutable geometry; GUI presentation fields cannot enter the worker map.
    manifest_ready = Signal(str, int, object)
    overview_ready = Signal(str, int, dict)
    detail_ready = Signal(str, int, dict)

    def __init__(self, path: str, analysis_path: str = "",
                 track_id: str = "", track_analysis_dir=None,
                 generation: int = 0, native_backend=None, detected_analysis=None):
        super().__init__()
        self.path = path
        self.analysis_path = analysis_path
        self.track_id = track_id
        self.track_analysis_dir = track_analysis_dir
        self.generation = int(generation)
        self.native_backend = native_backend
        self.detected_analysis = detected_analysis
        self.transient_analysis = False
        self.surface_ready = False
        self._surface_started = False
        self._reopened = False
        self.error = ''
        self._selected_read = None
        self._loaded_manifest = None
        self._loaded_manifest_receipt = None
        self._discard_requested = threading.Event()
        self.cache_writes = AnalysisWriteFence()

    def discard_cached_record(self):
        """Prevent an in-flight interactive cook from surviving Graveyard."""
        self._discard_requested.set()
        self.requestInterruption()

    def _load_stages(self, cache_dir=None) -> tuple[bool, bool, bool]:
        from soundbox.track_analysis import (
            SelectedCacheReplaced, SelectedRecordCancelled, SelectedRecordChanged,
            manifest_parse_session, selected_record_read,
        )
        cache_dir = self.track_analysis_dir if cache_dir is None else cache_dir
        self._loaded_manifest = None
        self._loaded_manifest_receipt = None

        def read(previous=None):
            with manifest_parse_session(), selected_record_read(
                    cache_dir, self.track_id, self.path,
                    should_cancel=self.isInterruptionRequested) as receipt:
                self._selected_read = receipt
                if previous is not None:
                    receipt.require_equivalent(previous)
                result = self._read_stages(cache_dir)
                if previous is not None and not all(result):
                    raise SelectedRecordChanged('Incomplete replacement waveform cache')
                self._loaded_manifest_receipt = receipt
                return result

        try:
            try:
                return read()
            except SelectedCacheReplaced:
                if (self.transient_analysis or self._surface_started or self._reopened
                        or self.isInterruptionRequested()):
                    raise
                self._reopened = True
                return read(self._selected_read)
        except SelectedRecordCancelled:
            return False, False, False
        finally:
            self._selected_read = None

    def _check_selected_read(self):
        if self._selected_read is not None:
            self._selected_read.check_current()

    def _read_stages(self, cache_dir) -> tuple[bool, bool, bool]:
        from soundbox.track_analysis import (
            equivalent_selected_manifest, load_detail, load_manifest, load_overview, SelectedRecordChanged,
        )

        cache_dir = self.track_analysis_dir if cache_dir is None else cache_dir
        from soundbox.analysis import identity
        try:
            observed_audio = identity(Path(self.path).stat()) if self.analysis_path else None
        except OSError:
            observed_audio = None
        manifest = load_manifest(cache_dir, self.track_id, self.path)
        if manifest is None:
            return False, False, False
        manifest = _apply_loaded_grid_contract(
            manifest, self.analysis_path)
        from soundbox.analysis import playback_data
        from soundbox.source_verification import SourceVerificationCache
        manifest = playback_data(manifest, self.detected_analysis, self.path,
            verification_cache=(SourceVerificationCache(Path(cache_dir))
                                if self.detected_analysis and cache_dir else None),
            should_cancel=self.isInterruptionRequested)
        manifest = self._prepare_prep_manifest(manifest, observed_audio)
        self._check_selected_read()
        prior = self._loaded_manifest
        if prior is not None and not equivalent_selected_manifest(prior, manifest, playback=True):
            raise SelectedRecordChanged('Playback metadata changed during selected preparation')
        self._loaded_manifest = manifest
        if prior is None:
            self.manifest_ready.emit(self.path, self.generation, deepcopy(manifest))
        if self.isInterruptionRequested():
            return True, False, False
        overview = load_overview(
            cache_dir, self.track_id, self.path)
        if self.isInterruptionRequested():
            return True, overview is not None, False
        # The compact overview is not the scrolling lane's final geometry.
        # Publish both surfaces together so a long cached track never grows or
        # changes palette when its signed ranges and native streams arrive.
        detail = load_detail(
            cache_dir, self.track_id, self.path, include_spectral=False)
        if self.isInterruptionRequested():
            return True, overview is not None, detail is not None
        if overview is None or detail is None:
            # A damaged/incomplete cache may be repaired below. Its provisional
            # silhouette must not become a visible first frame in the meantime.
            return True, overview is not None, detail is not None
        from soundbox.rekordbox_analysis import read_blue_preview, read_three_band_preview
        detail['_blue_preview'] = read_blue_preview(self.analysis_path)
        if self.isInterruptionRequested():
            return True, True, True
        detail['_three_band_preview'] = read_three_band_preview(self.analysis_path)
        if self.isInterruptionRequested():
            return True, True, True
        self._check_selected_read()
        self._surface_started = True
        if self.native_backend is not None:
            combined = {**manifest, **overview}
            if (detail is not None
                    and hasattr(
                        self.native_backend, "set_complete_analysis")):
                overview_ok, detail_ok = (
                    self.native_backend.set_complete_analysis(
                        combined, detail, self.generation))
                if overview_ok is not True or detail_ok is not True:
                    # A valid cache is not a ready deck when its generation's
                    # complete native surface could not be accepted.
                    return True, True, True
                if overview_ok:
                    overview["_native_uploaded"] = True
                if detail_ok:
                    detail["_native_uploaded"] = True
            elif self.native_backend.set_overview(combined, self.generation) is True:
                overview["_native_uploaded"] = True
            else:
                return True, True, True
        self._check_selected_read()
        if (self.native_backend is not None and not detail.get('_native_uploaded')):
            accepted = self.native_backend.set_audio_detail(detail.get('_audio_detail'), self.generation)
            if accepted is not True:
                return True, True, True
            detail['_native_uploaded'] = True
        self._check_selected_read()
        if overview is not None:
            # The non-native fallback also receives its final contour before
            # its first repaint, rather than a compact-only intermediate model.
            self.overview_ready.emit(
                self.path, self.generation, {**overview, **detail})
        if detail is not None:
            self._check_selected_read()
            self.surface_ready = True
            detail['_waveform_complete'] = True
            self.detail_ready.emit(self.path, self.generation, detail)
        return True, overview is not None, detail is not None

    def _prepare_prep_manifest(self, manifest, observed_audio):
        """Worker-only immutable long timeline bound to its loaded audio epoch."""
        if self.analysis_path and len(manifest.get('beats') or ()) >= 2048 and observed_audio is not None:
            from soundbox.mutation_domain import freeze_private_json
            from soundbox.grid_presentation import prepare_grid_geometry
            from soundbox.analysis import identity
            frozen = freeze_private_json(manifest['beats'])
            prepare_grid_geometry(frozen)
            try:
                unchanged = identity(Path(self.path).stat()) == observed_audio
            except OSError:
                unchanged = False
            if unchanged:
                manifest = {**manifest, 'beats': frozen, '_prep_audio_epoch': tuple(observed_audio)}
        return manifest

    def run(self):
        if self.transient_analysis or not self.track_analysis_dir:
            # A blocked publication does not forbid reading a valid existing
            # waveform. In particular a compatible AAC registration must not
            # send an already-cached hours-long set through another decode.
            if self.track_analysis_dir:
                from soundbox.track_analysis import SelectedRecordChanged
                try:
                    if all(self._load_stages(self.track_analysis_dir)):
                        return
                except SelectedRecordChanged as error:
                    self.error = str(error)
                    return
            # Audition hidden songs through the same checked analysis codec,
            # without recreating their canonical record. Signals/GPU uploads
            # retain the loaded bytes after this private directory is removed.
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(prefix='soundbox-audition-') as area:
                self._run(area)
        else:
            self._run(self.track_analysis_dir)

    def _run(self, cache_dir):
        try:
            if not cache_dir or not self.track_id:
                self.manifest_ready.emit(self.path, self.generation, {})
                return
            from soundbox.track_analysis import (
                analyze_soundfile, merge_import, store as track_store,
            )
            from soundbox.waveform_detail import analyze_imported, complete_import, DETAIL_MODEL
            from soundbox.track_analysis import load_manifest, is_dataless_source
            present = self._load_stages(cache_dir)
            checkpoint = lambda: not self.isInterruptionRequested()
            if self._reopened or not checkpoint():
                return
            receipt = self._loaded_manifest_receipt
            existing = (self._loaded_manifest if self._loaded_manifest is not None
                        and receipt is not None and receipt.still_current()
                        else load_manifest(cache_dir, self.track_id, self.path))
            # A valid old record plays immediately. Upgrade just the selected
            # local track; never turn launch into a full-library recook.
            if all(present) and (existing or {}).get("waveform_model") == DETAIL_MODEL:
                return
            if all(present) and is_dataless_source(self.path):
                return
            imported = None
            if self.analysis_path:
                from soundbox.rekordbox_analysis import read
                imported = read(self.analysis_path)
            prepared = (analyze_imported(
                    self.path, imported, checkpoint,
                    lambda: qt_detail_peaks(
                        self.path, checkpoint=checkpoint, supplement=True))
                        if complete_import(imported) else None)
            if prepared is None and not all(present) and checkpoint():
                native = (
                    analyze_soundfile(self.path, checkpoint=checkpoint)
                    or qt_detail_peaks(self.path, checkpoint=checkpoint)
                )
                prepared = merge_import(native, imported) if native is not None else None
            if prepared and checkpoint():
                if (existing or {}).get("cue_import", {}).get("source") == "rekordbox-db":
                    from soundbox.track_analysis import with_imported_cues
                    prepared = with_imported_cues(prepared, existing.get("cues") or [])
                self.cache_writes.publish(self.track_id, lambda: track_store(
                    cache_dir, self.track_id, self.path, prepared))
                if checkpoint() and not all(present):
                    self._load_stages(cache_dir)
                # A valid older cache is already on deck. Keep its completed
                # surface stable; the upgraded cache is ready for the next load.
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
        finally:
            if (self._discard_requested.is_set()
                    and cache_dir and self.track_id):
                from soundbox.track_analysis import discard_records
                discard_records(
                    cache_dir, (self.track_id,))



"""Waveform-first local analysis; source publication waits for musical results."""
from copy import deepcopy
from pathlib import Path
import tempfile
import threading

from soundbox import analysis, analysis_jobs, shared_imports, track_analysis
from soundbox.source_acquisition import SourceContract, acquire_source
from soundbox.native_media import METADATA_PENDING
from .workers import WaveformFillWorker


class AnalysisWaveformWorker(WaveformFillWorker):
    def __init__(self, library, track, job, cache_dir, prepare_cache):
        super().__init__(library, cache_dir)
        self.library, self.track, self.job_id = library, track, job['id']
        self.cache_dir, self.prepare_cache = cache_dir, prepare_cache
        self.stop = threading.Event()
        self.result = None
        self.setStackSize(16 * 1024 ** 2)

    def cancel(self):
        self.stop.set()
        self.requestInterruption()

    def run(self):
        from .audio_decode import qt_detail_peaks
        from soundbox.rekordbox_analysis import read
        from soundbox.waveform_detail import analyze_imported, complete_import
        track = self.track
        try:
            with tempfile.TemporaryDirectory(prefix='soundbox-waveform-first-') as area:
                root = Path(area)
                with acquire_source(SourceContract(track.path), root, should_cancel=self.stop.is_set) as captured:
                    self.prepare_cache(track.track_id)
                    imported = read(track.source_analysis_path) if track.source_analysis_path else None
                    checkpoint = lambda: not self.stop.is_set() and self._analysis_checkpoint()
                    try:bpm_hint = float(track.bpm or 0)
                    except (ValueError, TypeError):bpm_hint = 0
                    data = (analyze_imported(captured.path, imported, checkpoint,
                        lambda: qt_detail_peaks(str(captured.path), checkpoint=checkpoint, supplement=True))
                        if complete_import(imported) else None)
                    if data is None and checkpoint():
                        data = track_analysis.analyze_soundfile(captured.path, bpm_hint, checkpoint)
                        if data is None and checkpoint():
                            data = qt_detail_peaks(str(captured.path), checkpoint=checkpoint)
                        if data is not None:
                            data = track_analysis.merge_import(data, imported)
                    if data is None or self.stop.is_set():
                        raise RuntimeError('Waveform preparation cancelled or unavailable')
                    if track.source_cues is not None:
                        data = track_analysis.with_imported_cues(data, track.source_cues)
                    epoch = analysis.identity(captured.observation)
                    def verify():
                        nonlocal epoch
                        for _ in range(2):
                            if analysis.identity(track.path.stat()) == epoch:return
                            with acquire_source(SourceContract(track.path, captured.size, captured.sha256),
                                                root, should_cancel=self.stop.is_set) as checked:
                                epoch = analysis.identity(checked.observation)
                        if analysis.identity(track.path.stat()) != epoch:
                            raise RuntimeError(METADATA_PENDING)
                    for attempt in range(2):
                        verify()
                        expected = list(epoch)
                        stored = track_analysis.store(self.cache_dir, track.track_id, track.path, data,
                                                      expected_epoch=epoch)
                        if stored:break
                        changed = analysis.identity(track.path.stat()) != expected
                        verify()
                        if attempt:raise RuntimeError(METADATA_PENDING if changed else 'Waveform could not be saved')
                    verify()
                    self._publish_bpm(track)
                    self.result = dict(sha256=captured.sha256, epoch=epoch)
        except Exception as exc:
            self.result = exc


class AnalysisPriorityMixin:
    def _analysis_priority_pending(self):
        if self.lib is None or self._shutting_down:
            return False
        return any(job.get('state') == 'queued' and (track := self.lib.tracks_by_id.get(job.get('track_id')))
                   is not None and analysis_jobs.matches(job, self.lib, track)
                   for job in self.settings.get(analysis_jobs.KEY, []) if isinstance(job, dict))

    def _analysis_source_priority(self):
        """One source admission may run between captured analysis phases.

        A turn is scoped to the current source, never persisted or an authority.
        Same-song import/publication dependencies remain with their controllers.
        """
        scope = (str(self.lib.source), self.lib.source_library_id) if self.lib else None
        opportunity = (not self._shutting_down and not self._state_maintenance
                       and scope is not None and getattr(self, '_analysis_source_turn', None) == scope)
        prep = getattr(self, 'prep_controller', None)
        if getattr(self, '_analysis_worker', None) is None and prep is not None:
            for job in getattr(self, 'settings', {}).get(analysis_jobs.KEY, []):
                if ('reanalysis' in job and job.get('state') == 'queued'
                        and job['reanalysis']['native'] and prep.job(job['track_id']) is not None):
                    # Earlier accepted prep must reach its ACK before this new
                    # explicit detector captures the resulting source version.
                    return False
        return bool(self._analysis_priority_pending()
                    and (getattr(self, '_analysis_worker', None) is not None or not opportunity))

    def _analysis_source_admitted(self):
        # Consume only after the source owner accepts a real task. Refusals,
        # native-owner backoff and unavailable dependencies leave the turn open.
        self._analysis_source_turn = None

    def _analysis_lane_released(self):
        owner = getattr(self, '_analysis_owner', None)
        if (owner is not None and not owner.stopping
                and not self._shutting_down and not self._state_maintenance
                and getattr(self, '_analysis_queue', None)):
            # The source worker has joined before idle delivery. Resume the
            # waiting local phase before a completion's queued source successor
            # can take another turn; its own prerequisite may still defer it.
            self._start_next_analysis()

    def _analysis_offer_source_turn(self, library):
        if getattr(self.tag_controller, '_analysis_fair_kind', ''):
            return
        self._analysis_source_turn = None
        if (self._shutting_down or self._state_maintenance or self.lib is None
                or (str(library.source), library.source_library_id)
                    != (str(self.lib.source), self.lib.source_library_id)):
            return
        tags = self.tag_controller
        if (tags.busy or tags.checking or getattr(tags, 'admission_paused', False)
                or getattr(tags, 'prep_priority', False)):
            return
        self._analysis_source_turn = (str(self.lib.source), self.lib.source_library_id)
        AnalysisPriorityMixin._offer_library_turn(self, ordinary=False)

    def _connect_library_turns(self):
        from .task_owner import DeferredCall

        # A release emits changed before idle. Queue ahead of individual
        # changed listeners, but offer work only after a real idle signal.
        self._library_released = False
        self._library_turn_wakeup = DeferredCall(self._deliver_library_turn, self)
        self.tag_controller.changed.connect(self._library_turn_wakeup.schedule)
        self.tag_controller.idle.connect(self._queue_library_turn)

    def _queue_library_turn(self):
        self._library_released = True
        self._library_turn_wakeup.schedule()

    def _deliver_library_turn(self):
        if self._library_released:
            self._library_released = False
            self._offer_idle_library_turn()

    def _offer_idle_library_turn(self):
        """Offer joined lane releases to waiting domains in rotating order."""
        tags = self.tag_controller
        if (self.lib is None or self._shutting_down or self._state_maintenance
                or tags._closing or tags.quit_requested or tags.owner.stopping
                or tags.busy or tags.checking or tags.admission_paused or tags.prep_priority
                or tags.source_ack_pending or tags.tag_ack_pending or tags.state_commit_owned
                or tags._analysis_blocks_source() or getattr(tags, '_analysis_fair_kind', '')):
            return
        tags._ordinary_turn = True
        try:
            AnalysisPriorityMixin._offer_library_turn(self, ordinary=True)
        finally:
            tags._ordinary_turn = False

    def _offer_library_turn(self, *, ordinary):
        tags = self.tag_controller
        # Offer every existing head its normal admission checks before the next
        # DSP phase. A dependent/failed head cannot strand an unrelated queue,
        # and no accepted source FIFO is reordered to manufacture a runnable job.
        domains = (('tags', tags, '_pump_tag_intent'),
                   ('cues', tags, '_start_next_cue'),
                   ('grid', getattr(self, 'grid_controller', None), '_drain'),
                   ('prep', getattr(self, 'prep_controller', None), 'pump'),
                   ('playlists', getattr(self, 'playlist_controller', None), 'pump'),
                   ('tag-definitions', getattr(self, 'tag_definition_controller', None), 'pump'),
                   ('metadata', getattr(self, 'metadata_controller', None), 'pump'),
                   ('registration', getattr(self, 'shared_import_controller', None), 'pump'),
                   ('analysis', getattr(self, 'native_analysis_controller', None), 'pump'),
                   ('removal', getattr(self, 'removal_controller', None), 'pump'))
        # Both release paths share one cursor and the same domain order.
        # Timer-only admissions can lose every idle interval to a source pump.
        prep = getattr(self, 'prep_controller', None)
        domains += (('tag-admission', getattr(tags, 'tag_state_lane', None), 'pump'),
                    ('prep-admission', getattr(prep, 'state_lane', None), 'pump'))
        for name in ('playlist', 'tag_definition', 'metadata', 'removal'):
            controller = getattr(self, name + '_controller', None)
            domains += ((name + '-admission', getattr(controller, 'admission', None), 'pump'),)
        scope = (str(self.lib.source), self.lib.source_library_id)
        cursor = (getattr(self, '_analysis_source_cursor', 0)
                  if getattr(self, '_analysis_source_cursor_scope', None) == scope else 0)
        for offset in range(len(domains)):
            index = (cursor + offset) % len(domains)
            kind, controller, method = domains[index]
            if ordinary or kind.endswith('-admission'):
                if kind == 'tags':
                    if not tags.pending or (tags._tag_waiting and tags._tag_timer.isActive()):
                        continue
                elif kind == 'cues':
                    if not tags._cue_queue:
                        continue
                elif kind == 'grid':
                    if not tags.grid_waiting:
                        continue
                elif kind == 'removal':
                    if not tags.foreground_waiting:
                        continue
                elif not getattr(controller, 'pending', None):
                    continue
            if ordinary and not kind.endswith('-admission'):
                # A durable row is not necessarily scheduled. Let the domain
                # withdraw its wakeup or pause delivery without losing its place.
                timer = getattr(controller, 'timer', None)
                if timer is not None:
                    wakeup = getattr(controller, '_pump_wakeup', None)
                    if timer.signalsBlocked() or not (timer.isActive() or wakeup and wakeup.pending):
                        continue
            pump = getattr(controller, method, None)
            tags._analysis_fair_kind = kind
            try:
                if pump is not None:
                    pump()
            finally:
                tags._analysis_fair_kind = ''
            if self.lib is None or scope != (str(self.lib.source), self.lib.source_library_id):
                break
            if tags.busy or tags.checking or getattr(tags, 'state_commit_owned', False):
                self._analysis_source_cursor_scope = scope
                self._analysis_source_cursor = (index + 1) % len(domains)
                break
            if (getattr(tags, 'prep_priority', False)
                    or getattr(tags, 'source_ack_pending', False) or getattr(tags, 'tag_ack_pending', False)):
                break

    def _analysis_local_admitted(self):
        self._analysis_source_turn = None

    def _analysis_source_busy(self):
        # Deferred cue/grid intentions must not deadlock their own local-analysis
        # prerequisite. Actual source work and identity probes still finish first.
        tags = self.tag_controller
        return bool(tags.busy or tags.checking or tags.admission_paused)

    def _analysis_prerequisite_ready(self, track, job):
        for pending in self.settings.get(shared_imports.KEY, []):
            if ((pending['source'], pending['library_id']) == (str(self.lib.source), self.lib.source_library_id)
                    and any(item['id'] == track.track_id for item in pending['tracks'])
                    and pending['request'] is None and not pending.get('media_ready')):
                self.shared_import_controller.schedule()
                if pending.get('error'):
                    previous = self.settings.get(analysis_jobs.KEY, [])
                    self.settings[analysis_jobs.KEY] = analysis_jobs.failed(previous, job['id'],
                        'Audio preparation needs attention: '+pending['error'])
                    if not self._save_state():self.settings[analysis_jobs.KEY] = previous
                return False
        if 'reanalysis' in job:
            prep = getattr(self, 'prep_controller', None)
            if prep is not None:
                pending = prep.state_lane.job(track.track_id)
                waiting_admission = any(row.get('tid') == track.track_id for row in prep.state_lane.queue)
                waiting_native = job['reanalysis']['native'] and pending is not None and pending.get('native_ready')
                if waiting_admission or waiting_native:
                    if pending is not None and pending.get('error'):
                        before = self.settings.get(analysis_jobs.KEY, [])
                        self.settings[analysis_jobs.KEY] = analysis_jobs.failed(before, job['id'],
                            'Earlier cue/grid edits need attention: ' + pending['error'])
                        if not self._save_state():self.settings[analysis_jobs.KEY] = before
                    prep.schedule()
                    return False
        if 'reanalysis' in job or job.get('waveform_sha256'):
            return True
        if self._analysis_worker is not None or self._analysis_source_busy():
            return False
        worker = AnalysisWaveformWorker(self.lib, deepcopy(track), job,
                                        self._track_analysis_dir, self._prepare_grid_cache)
        self._analysis_local_admitted()
        self._analysis_worker = worker
        worker.set_playback_active(self.player_bar.is_playing())
        worker.bpm_ready.connect(lambda value, ww=worker: self._on_waveform_bpm_ready(ww, value))
        self._analysis_owner.adopt(worker, self._analysis_waveform_retired)
        worker.start()
        return False

    def _analysis_waveform_retired(self, worker):
        self._analysis_worker = None
        if self._shutting_down or self._analysis_owner.stopping:
            return
        if worker.stop.is_set():
            self._analysis_offer_source_turn(worker.library)
            self._schedule_next_analysis()
            return
        if isinstance(worker.result, Exception) and str(worker.result) == METADATA_PENDING:
            self._analysis_offer_source_turn(worker.library)
            self._schedule_next_analysis(2000)
            return
        pending = self.settings.get(analysis_jobs.KEY, [])
        try:
            if isinstance(worker.result, Exception):
                raise worker.result
            track = self.lib.tracks_by_id.get(worker.track.track_id) if self.lib else None
            job = next((j for j in pending if j['id'] == worker.job_id), None)
            if track is None or job is None or not analysis_jobs.matches(job, self.lib, track):
                raise ValueError('Waveform belongs to its original song; analysis intention preserved')
            updated = analysis_jobs.wave_ready(pending, worker.job_id, worker.result['sha256'], worker.result['epoch'])
            if not (job['preferences']['bpm'] or job['preferences']['key']):
                updated = analysis_jobs.finish(updated, worker.job_id)
            self.settings[analysis_jobs.KEY] = updated
            if not self._save_state():
                self.settings[analysis_jobs.KEY] = pending
                raise OSError('Waveform completion could not be saved')
            self.player_bar.refresh_audio_detail(str(track.path))
        except Exception as exc:
            self.settings[analysis_jobs.KEY] = analysis_jobs.failed(pending, worker.job_id, exc)
            if not self._save_state():
                self.settings[analysis_jobs.KEY] = pending
            self._flash_status(f'Couldn’t prepare waveform: {exc}', 15)
            # Remove this failed head from the RAM queue; other songs keep moving.
            self._analysis_queue = [entry for entry in self._analysis_queue if entry[3] != worker.job_id]
        self._analysis_offer_source_turn(worker.library)
        self._schedule_next_analysis()

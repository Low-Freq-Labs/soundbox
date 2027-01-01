"""Single-recording repair for local imports and native Collection tracks."""
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from soundbox import imports
from .workers import OneShotTask


def locate_selected(window, track_id, selected=None, *, approved_epoch=None):
    """Keep the selected song and file observation through picker/confirmation."""
    w = window
    if w._shutting_down or w._state_maintenance or getattr(w, '_usb_format_device', ''):
        return
    record = w.imported.get(track_id)
    if record is None or not imports.missing({track_id: record}):
        return
    scope = w._capture_relink_scope({track_id: record})
    if track_id not in scope['records']:
        w._flash_status('Missing native audio needs a rekordbox location repair', 15)
        return
    if selected is None:
        selected = _pick(w, Path(record['path']))
    if not selected or not w._relink_scope_current(scope, track_id):
        return
    path = Path(selected).expanduser()
    if not imports.is_audio(path):
        w._flash_status('Choose an audio recording', 15)
        return
    w._relink_search = scope
    owner = w._import_task_owner()
    worker = OneShotTask(
        lambda: imports.observe_import(path, should_cancel=worker.cancellation.is_set),
        log_label='Selected recording location')

    def current():
        return (w._relink_search is scope and w._relink_scope_current(scope, track_id)
                and not worker.cancellation.is_set())

    def retired(job):
        if not current():
            return
        if w._defer_state_delivery(lambda: retired(job)):
            return
        observed = job.result
        if isinstance(observed, Exception) or observed is None or not observed.current():
            w._flash_status('That recording changed or could not be read; choose the file again', 15)
            return
        digest = scope['records'][track_id].get(imports.AUDIO_SHA256_KEY)
        has_digest = (type(digest) is str and len(digest) == 64
                      and all(char in '0123456789abcdef' for char in digest))
        if has_digest and digest != observed.record[imports.AUDIO_SHA256_KEY]:
            w._flash_status('This file doesn’t match the saved recording; choose the original file', 15)
            return
        if approved_epoch is not None and observed.epoch != approved_epoch:
            w._flash_status('The selected recording changed. Choose it again.', 15)
            return
        if not has_digest and approved_epoch is None:
            title = w.titles.get(track_id) or Path(record['path']).stem
            if QMessageBox.question(
                    w, 'Use this recording?',
                    f'Use “{path.name}” for “{title}”?\n\n{path}\n\n'
                    'Your playlists and saved edits will stay attached to this track.',
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        # The modal can dispatch another picker, a source change or Restore.
        if not current() or not observed.current():
            return
        found = imports.RelinkSearch()
        found[track_id] = path
        found.proofs[track_id] = observed.epoch
        accepted = w._apply_relinks(found, expected=scope, observations={track_id: observed})
        if accepted:
            w._flash_status('Relinked 1 ✓', 15)

    owner.adopt(worker, retired)
    w._update_device_action_state()
    worker.start()


def _pick(window, old):
    return QFileDialog.getOpenFileName(
        window, 'Locate original recording', str(old.parent),
        'Audio files (' + ' '.join('*' + ext for ext in sorted(imports.AUDIO_EXTS)) + ')')[0]


def relocate_missing(w, tid):
    import tempfile
    from soundbox import file_locations
    from soundbox.native_media import capture_media
    from .relocation_dialog import RelocationDialog
    from .track_info import ArtworkWorker

    lib = w.lib
    track = lib.tracks_by_id.get(tid) if lib else None
    if track is None:
        return
    old = track.path
    token = object()
    w._location_request = token
    scope = (lib.source, lib.source_library_id, track.source_uuid, track.native_id, track.native_path)
    title = w.titles.get(tid) or track.name or old.name
    source_title = track.name
    source_artist = track.artist

    def current():
        return (w._location_request is token and not w._shutting_down and not w._state_maintenance
                and not getattr(w, '_usb_format_device', '') and w.lib is lib
                and lib.tracks_by_id.get(tid) is track and track.path == old
                and scope == (lib.source, lib.source_library_id, track.source_uuid,
                              track.native_id, track.native_path))

    if not current():
        return
    if not file_locations.is_missing(old):
        w._browser_observations.schedule()
        w._flash_status('Location changed. Checking files again…', 5)
        return
    artist = w.overrides.get(tid) or track.artist
    seconds, rate = track.total_time, track.info.get('sampleRate')
    record = w.imported.get(tid, {})
    local = tid in w.imported and w._local_relink_binding(tid) is not None
    bookmark = record.get(file_locations.BOOKMARK_KEY)
    size = track.size
    dialog = None
    pending = None

    def run(fn, deliver, message):
        nonlocal pending
        if not current() or pending is not None:
            return
        dialog.busy(True, message)
        def finished(task):
            nonlocal pending
            if task is not pending:
                return
            pending = None
            if not current() or task.cancellation.is_set():
                dialog.reject()
                return
            if not file_locations.is_missing(old):
                dialog.reject()
                w._browser_observations.schedule()
                w._flash_status('The original file is available again', 8)
                return
            if isinstance(task.result, Exception):
                dialog.idle('Could not read that recording. Choose another file or search again.')
                return
            deliver(task.result)
        pending = OneShotTask(fn)
        w._import_task_owner().start(pending, finished)

    def use(candidate, *, automatic=False):
        path, epoch = candidate
        if not current():
            dialog.reject()
            return
        dialog.review.set_track(None)
        if local:
            if automatic and not record.get(imports.AUDIO_SHA256_KEY):
                dialog.show_files([candidate], 'Check this recording before relocating.')
                return
            dialog.accept()
            if current():
                locate_selected(w, tid, str(path), approved_epoch=epoch)
            return

        def capture():
            if file_locations.file_epoch(path) != epoch:
                raise ValueError('Recording changed')
            with tempfile.TemporaryDirectory(prefix='soundbox-locate-') as scratch:
                media = capture_media(path, scratch)
            if media.epoch != epoch:
                raise ValueError('Recording changed')
            matched = automatic and file_locations.recording_matches(
                path, title=source_title, artist=source_artist, seconds=seconds, sample_rate=rate,
                expected_format=old.suffix)
            media.revalidate()
            return media, matched

        def checked(result):
            media, matched = result
            if automatic and not matched:
                dialog.show_files([candidate], 'Could not verify a unique match. Check this recording.')
                return
            dialog.accept()
            if current():
                _save_native(w, lib, track, media)
        run(capture, checked, 'Checking recording…')

    def search():
        def find():
            paths = file_locations.relocation_candidates(old, size, bookmark, title=title)
            choices = []
            for path in paths:
                try:
                    choices.append((path, file_locations.file_epoch(path)))
                except OSError:
                    continue
            return choices

        def found(choices):
            if not choices:
                dialog.idle('No matches found. Choose the file manually if it was renamed.')
            elif len(choices) == 1:
                use(choices[0], automatic=True)
            else:
                dialog.show_files(choices, f'{len(choices)} possible matches')
        run(find, found, 'Searching nearby folders and Spotlight…')

    def manual():
        if not current():
            dialog.reject()
            return
        if dialog.selected():
            dialog.review.set_track(None)
        selected = _pick(dialog, old)
        if not current():
            dialog.reject()
            return
        if not selected:
            if dialog.selected():
                dialog.review.set_track(dialog.overview.track)
            return
        def observe():
            path = Path(selected).resolve(strict=True)
            return path, file_locations.file_epoch(path)
        run(observe, lambda item: dialog.show_files([item], 'Selected file'), 'Checking file…')

    def close(_result):
        nonlocal pending
        if pending is not None:
            pending.cancel()
            pending = None
        dialog.deleteLater()

    def present(image=None):
        nonlocal dialog
        if not current():
            return
        dialog = RelocationDialog(w, title, artist, track, image, current)
        dialog.finished.connect(close)
        dialog.search.connect(search)
        dialog.browse.connect(manual)
        dialog.use_file.connect(lambda: use(dialog.selected()))
        dialog.open()

    cache = getattr(w, 'art_cache', None)
    if cache is None:
        present()
    else:
        worker = ArtworkWorker(lambda: cache.image_path(tid), side=108)
        w._import_task_owner().start(worker, lambda task: present(task.image))


def _save_native(w, lib, track, media):
    from soundbox import media_conversion_jobs, rekordbox_locator_store as locator
    from soundbox.rekordbox_write import WriteProofError
    from . import source_jobs
    from .playback_navigation import song_pin, source_scope

    tags = w.tag_controller
    tid = track.track_id
    if (lib.source_kind != 'rekordbox-db' or track.imported or track.source_native_id
            or tid in lib.source_binding_issues or tid in w.imported or track.native_path != track.path):
        w._flash_status('This source needs location repair in rekordbox', 15)
        return
    if (not tags.verified or w._refresh_worker is not None or tags.source_job_owned
            or w._device_blocks_source_drain() or w.media_controller.path_change_pending(tid)
            or tid in w.hidden or any(tid in bag for bag in w.removals.values())):
        w._flash_status('Library busy or unavailable. Try relocating again when ready.', 12)
        return
    source, library_id = source_jobs.scope(lib)
    job = dict(source=source, library_id=library_id, ids=[tid])
    try:
        if (media_conversion_jobs.metadata_relocation_pending(w.settings, job)
                or any(tid in row.get('ids', ()) or row.get('track_id') == tid
                       for queue in source_jobs.validated(w.settings).values()
                       for row in source_jobs.selected(queue, lib))):
            raise ValueError('Finish pending edits for this recording before relocating')
    except (ValueError, WriteProofError) as error:
        w._flash_status(str(error), 15)
        return
    native, uuid, old = track.native_id, track.source_uuid, str(track.native_path)
    previous = source_scope(lib), song_pin(track)
    root = tags.data_root

    def work():
        authority = locator.load_authority(root / 'rekordbox-media-locator-authority.json',
                                           Path(source), library_id)
        if authority is None:
            raise WriteProofError('This library needs location permission. Relocate in rekordbox and refresh.')
        tags._recover_pending(lib)
        store = locator.LocatorStore(authority, root)
        if store.reconnect(native, uuid, old, media) != 'committed':
            raise WriteProofError('Location was not saved')
        fresh = tags.readback_library(lib)
        row = fresh.tracks_by_id.get(native)
        if (source_jobs.scope(fresh) != (source, library_id) or row is None
                or row.source_uuid != uuid or str(row.native_path) != media.path):
            raise WriteProofError('Location saved but readback changed. Refresh the library.')
        return fresh

    def finished(task):
        if w._shutting_down or w.lib is not lib:
            return
        if task.error:
            w._flash_status(str(task.error), 15)
        elif w._on_refresh_done(task.result, prepared_native_ids=(native,)) is not False:
            w._rebind_playback_path(tid, old, media.path, previous=previous)
            w._browser_observations.schedule()
            w._flash_status('Recording relocated ✓', 8)
        else:
            w._flash_status('Location saved. Refresh the library to see it.', 15)

    if not tags.run_media_job(work, finished):
        w._flash_status('Library busy. Try relocating again when ready.', 12)

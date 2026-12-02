"""Explicit single-recording repair for missing, unregistered local imports."""
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from soundbox import imports
from .workers import OneShotTask


def locate_selected(window, track_id):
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
    selected, _filter = QFileDialog.getOpenFileName(
        w, 'Locate original recording', str(Path(record['path']).parent),
        'Audio files (' + ' '.join('*' + ext for ext in sorted(imports.AUDIO_EXTS)) + ')')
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
        if not has_digest:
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

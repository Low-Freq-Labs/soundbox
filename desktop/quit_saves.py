"""Normal Quit verifies restartable intentions and waits for active saves."""
from collections.abc import Callable, Collection
from copy import deepcopy
from typing import Protocol

from PySide6.QtCore import QObject, QTimer

from soundbox.state_io import StateChangedError


QUEUES = ('shared_import_jobs', 'analysis_jobs', 'native_analysis_jobs', 'media_conversion_jobs',
          'pending_prep_edits', 'rekordbox_playlist_edits', 'pending_tag_definitions',
          'pending_tag_assignments', 'pending_metadata_edits', 'usb_settings_edits')
METADATA = ('pending_metadata_edits', 'source_truth_migration', 'source_truth_alias_next')


class PendingSaveReason(Protocol):
    """Host admission decision for the exact proposed retained queue keys."""

    def __call__(self, *, retained: Collection[str]) -> str:
        ...


def failed_intentions(settings):
    """Only failed persisted-domain candidates; RAM drafts never enter this proof."""
    values = {key: value for key in QUEUES if isinstance(value := settings.get(key), list)
              and value and any(isinstance(row, dict) and row.get('error') for row in value)}
    if any(key in values for key in METADATA) or any(
            isinstance(settings.get(key), dict) and settings[key].get('error') for key in METADATA):
        values.update((key, settings[key]) for key in METADATA if settings.get(key))
    removal = settings.get('graveyard_delete_intent')
    if isinstance(removal, dict) and removal.get('error'):
        values['graveyard_delete_intent'] = removal
    return deepcopy(values)


def _idle_intentions(window):
    """Get complete restart queues for explicit Quit, never for source changes.

    A prepared grid can reserve the writer until restart. Waiting for a title,
    import or playlist behind it to publish would deadlock Quit. The checkpoint
    must still prove each complete queue and the host must recheck all workers.
    """
    if getattr(window, '_state_repository', None) is None:
        return {}
    settings = window.settings
    values = {}
    for name, key in (('playlist_controller', 'rekordbox_playlist_edits'),
                      ('tag_definition_controller', 'pending_tag_definitions'),
                      ('shared_import_controller', 'shared_import_jobs'),
                      ('usb_settings_controller', 'usb_settings_edits')):
        if not settings.get(key):
            continue
        controller = vars(window).get(name)
        if key == 'usb_settings_edits' and getattr(controller, '_completed', None) is not None:
            # The worker has joined but its readback still needs an ACK.
            # A failed ACK is handled separately by retention_capture().
            continue
        check = getattr(controller, 'queue_error', None)
        if callable(check) and not check():
            values[key] = settings[key]
    metadata = getattr(window, 'metadata_controller', None)
    capture = getattr(metadata, 'quit_retained_intentions', None)
    if callable(capture):
        values.update(capture())
    return values


class QuitSaves(QObject):
    def __init__(self, window, *, pending_save_reason: PendingSaveReason,
                 defer_quit_for_saves: Callable[[], bool]):
        super().__init__(window)
        self.window = window
        self._pending_save_reason = pending_save_reason
        self._defer_quit_for_saves = defer_quit_for_saves
        self.requested = False
        self.wait_reason = ''
        self.checkpoint = None
        self.verified = None
        self._metadata_retention = None
        self._source_scope = None
        self.error = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.poll)

    def cancel(self):
        """A veto ends this Quit, including consent for its exact unsaved edits."""
        self.requested = False
        prep = getattr(self.window, 'prep_controller', None)
        if getattr(prep, 'quit_discard_pending', False):
            prep.cancel_quit()

    def retained(self):
        if self.verified is None:return ()
        repository, proof, values = self.verified
        w = self.window
        from .source_jobs import ownership
        if (w._state_repository is repository and repository.current_verification(proof)
                and self._source_scope==ownership(getattr(w,'lib',None))
                and all(w.settings.get(key) == value for key, value in values.items())
                and (self._metadata_retention is None or self._metadata_retention[0].import_failure_retention_current(
                    self._metadata_retention[1]))):
            return tuple(values)
        self.verified = None
        self._metadata_retention = None
        return ()

    def defer(self, *, requested):
        from .state_commit import StateCommitter
        w = self.window
        if requested:
            self.requested = True
            self.error = None
        if self.checkpoint is None and self.error is None:
            from .source_jobs import ownership,retained_intentions,KEYS
            source_scope=ownership(getattr(w,'lib',None))
            values = failed_intentions(w.settings)
            tags = getattr(w, 'tag_controller', None)
            retain_tags = getattr(tags, 'quit_retained_intentions', lambda: {})
            values.update(deepcopy(retain_tags()))
            quitting_prep = getattr(getattr(w, 'prep_controller', None), 'quit_requested', False)
            if quitting_prep:
                # Explicit Quit keeps the last durable prep state. An unsaved
                # error badge must not become a required canonical checkpoint.
                values.pop('pending_prep_edits', None)
            for key in KEYS:
                values.pop(key,None)
            values.update(deepcopy(retained_intentions(w, parking=self.requested and quitting_prep)))
            if self.requested:
                values.update(deepcopy(_idle_intentions(w)))
            metadata=getattr(w,'metadata_controller',None)
            capture_dependencies=getattr(metadata,'import_failure_retention_capture',lambda:None)
            dependencies=capture_dependencies()
            if dependencies is None and self.requested and quitting_prep:
                dependencies = getattr(metadata, 'quit_import_retention_capture', lambda: None)()
            if dependencies is not None:values.update(deepcopy(dependencies['values']))
            acknowledgements=[]
            for name in ('playlist_controller','tag_definition_controller','usb_settings_controller','removal_controller'):
                controller=(vars(w).get(name) if name=='usb_settings_controller' else getattr(w,name,None))
                ack=getattr(controller,'ack',None)
                captured=ack.retention_capture() if ack is not None else None
                if captured is not None:
                    acknowledgements.append((ack,captured));values[ack.key]=deepcopy(captured['queue'])
            remaining = self._pending_save_reason(retained=values)
            self.wait_reason = remaining
            if values and not remaining:
                repository = getattr(w, '_state_repository', None)
                if repository is not None:
                    if getattr(w, '_state_committer', None) is None:w._state_committer = StateCommitter(w)
                    owner = object(); self.checkpoint = owner
                    checkpoint_token=None
                    expected={('settings',key):value for key,value in values.items()
                              if key not in {ack.key for ack,_captured in acknowledgements}}
                    def current():
                        return bool(self.checkpoint is owner and not w._shutting_down
                            and w._state_repository is repository
                            and ownership(getattr(w,'lib',None))==source_scope
                            and all(w.settings.get(key) == value for key, value in values.items())
                            and (dependencies is None or metadata.import_failure_retention_current(
                                dependencies,checkpoint_token=checkpoint_token))
                            and all(ack.retention_current(captured) for ack,captured in acknowledgements))
                    def complete(payload, proof):
                        def finish():
                            if getattr(w._state_committer,'_active',False):
                                QTimer.singleShot(10,self,finish);return
                            if not current() or not repository.current_verification(proof):
                                failed(StateChangedError('Saved source acknowledgement changed before Quit'));return
                            for ack,captured in acknowledgements:
                                if not ack.release_retained(captured,payload[ack.key]):
                                    failed(StateChangedError('Saved source acknowledgement lost its Quit owner'));return
                            self.checkpoint = None
                            self.verified = repository, proof, payload
                            self._source_scope=source_scope
                            self._metadata_retention=(metadata,dependencies) if dependencies is not None else None
                            if self.requested:self.poll()
                        QTimer.singleShot(0,self,finish)
                    def failed(error):
                        self.checkpoint = None; self.error = error; self.cancel()
                        w._flash_status('Could not verify saved edits for Quit — ' + str(error), 20)
                    def capture():
                        return deepcopy(values), expected, ()
                    def validate(payload):
                        with repository.area.lock:
                            if (repository.recovery is not None or not repository.writable
                                    or repository.area.journal.exists()):
                                raise StateChangedError('Canonical recovery must finish before saved edits can be retained')
                            for ack,captured in acknowledgements:
                                for candidate in (captured['before'],captured['desired']):
                                    try:repository.verify_selected_values({('settings',ack.key):candidate})
                                    except StateChangedError:continue
                                    expected[('settings',ack.key)]=deepcopy(candidate)
                                    payload[ack.key]=deepcopy(candidate)
                                    break
                                else:raise StateChangedError('Saved source queue differs from both verified ACK outcomes')
                        return payload
                    checkpoint_token=w._state_committer.queue_checkpoint(capture, complete, failed, current=current,
                                                                         validate=validate, with_verification=True)
                else:
                    self.cancel()  # No canonical proof can authorize this close.
            elif 'attention' in remaining.lower() or 'retry or discard' in remaining.lower():
                self.cancel()  # RAM/storage errors need explicit recovery.
        if self.requested and self.error is None:self.timer.start(50)

    def poll(self):
        w = self.window
        if not self.requested or w._shutting_down:return
        if self._defer_quit_for_saves():
            return  # defer() owns the next wakeup; failures remain visible.
        self.requested = False
        w.close()

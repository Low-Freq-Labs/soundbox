"""One desktop owner for tag/cue saves through finished delivery and join."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QObject, QThread, Signal, QEventLoop, QTimer

from soundbox import rekordbox_db, smart_playlist_order
from soundbox.native_ack import checked_root
from soundbox.native_edit_ack import current_receipt, edit_acks
from soundbox.native_paths import validate_track_path
from soundbox.rekordbox_cue_store import PilotCueStore, load_cue_authority
from soundbox.rekordbox_cues import CueEdit
from soundbox.rekordbox_grid_store import PilotGridStore, load_grid_authority
from soundbox.rekordbox_write import WriteProofError, _regular
from soundbox.state_repository import StateChangedError, VerificationChanged
from soundbox.rekordbox_tags import (
    LiveTagStore, SelectedTagTrack, TagWriteRequest, load_authority,
)
from .task_owner import TaskOwner
from .cue_session import display, intent_for, native_key, overlay
from .native_timing import CommandTiming, now, phase
from .tag_assignment_intents import TagAssignmentIntents, _VerifiedTagReadback, verified_readback, restore_request


def device_blocks_library_work(window) -> bool:
    """Keep native edits behind CDJ capture, independent of frozen copies."""
    if not getattr(window, '_device_operation_owned', lambda:False)():
        return False
    coordinator = getattr(window, '_device_coordinator', None)
    cdj = getattr(window, '_cdj_exports', None)
    lanes = tuple(getattr(cdj, 'lanes', {}).values())
    if any(lane.delta_worker is not None or lane.worker is not None and lane.phase == 'planning'
           for lane in lanes):
        return True
    targets = set(getattr(window, '_device_finalization_mounts', {}))
    targets.update(row.get('dev', '') for row in getattr(window, '_source_sync_waiting', None) or ())
    operations = getattr(coordinator, 'operations', {})
    states = tuple(operations.values())
    if not states and getattr(coordinator, 'active', None) is not None:
        states = (coordinator.active,)
    for state in states:
        if any(lane.state is state for lane in lanes):
            continue
        targets.add(state.command.target.path)
    if not targets:
        if states:
            return False
        # A request awaiting a prior source edit must let that edit finish.
        return getattr(window, '_device_blocks_source_drain', lambda: True)()
    profiles = getattr(window, '_device_profiles', {})
    return any(getattr(profiles.get(target), 'kind', '') not in
               {'stock_ipod', 'dual_boot', 'rockbox'} for target in targets)


class _TagTask(QThread):
    def __init__(self, callback, *, operation='probe', admitted_at=None, enqueued_at=None):
        super().__init__()
        self.callback = callback
        self.result = None
        self.error = ""
        self.operation = operation
        self.timing=CommandTiming(operation,admitted_at=admitted_at,enqueued_at=enqueued_at)

    def run(self):
        def outcome():
            return 'failed' if self.error else 'waiting' if isinstance(self.result,dict) and self.result.get('waiting') else 'finished'
        with self.timing.execution(outcome):
            try:
                self.result = self.callback()
            except Exception as exc:  # noqa: BLE001 - report on the GUI thread
                self.error = str(exc) or type(exc).__name__


class TagEditController(TagAssignmentIntents, QObject):
    changed = Signal()
    idle = Signal()
    saved = Signal(object)
    failed = Signal(str)
    cue_saved = Signal(object, str)
    cue_changed = Signal(str)

    def __init__(self, data_root: Path, parent=None, *, store_factory=None, loader=None,
                 cue_store_factory=None, intent_owner=None):
        super().__init__(parent)
        # Bind the application directory once. Never resolve recovery descendants.
        self._data_path = data_root
        self.data_root = data_root.resolve()
        self.owner = TaskOwner(self)
        self.lib = None
        self.prep_priority = False
        self.prep_update_status = ''
        self.verified = False
        self.busy = False
        self._pending = None
        self._store = None
        self._store_identity = None
        self._store_factory = store_factory or self._make_store
        self._requires_authority = store_factory is None
        self._authority = None
        self._metadata_field_authorities = {}
        self._metadata_profile_authorities = {}
        self._metadata_save_candidates = {}
        self._legacy_metadata_authority = None
        self._metadata_field_identity = None
        self.metadata_permission_epoch = object()
        self._metadata_permission_captures = {}
        self.checking = False
        self._ready = not self._requires_authority
        self._probe_error = ""
        self._loader = loader
        self._cue_store_factory = cue_store_factory or self._make_cue_store
        self._requires_cue_authority = cue_store_factory is None
        self._production_source_observation = (store_factory is None
            and cue_store_factory is None and loader is None)
        self._cue_authority = None
        self._observed_native_version = None
        self._native_version_scope = None
        self._native_version_task = None
        self._native_permission_candidate = None
        self._native_support_refresh_epoch = object()
        self._cue_store = None
        self._cue_store_identity = None
        self._busy_kind = ''
        self.last_operation = 'tags'
        self._pending_cue = None
        self._cue_queue = []
        self._cue_aliases = {}
        self._closing = False
        self.grid_waiting = False
        self.grid_update_status = ''
        self.playlist_update_status = ''
        self.registration_update_status = ''
        self.analysis_update_status = ''
        self.definition_update_status = ''
        self.metadata_update_status = ''
        self.admission_paused = False
        self._state_commit_token = None
        self._source_ack_tokens=set()
        self.foreground_waiting = False
        self._ordinary_turn = False
        self._init_tag_intents(intent_owner if intent_owner is not None else
            parent if parent is not None and hasattr(parent, 'settings') and hasattr(parent, '_save_state') else None)

    @property
    def status_text(self):
        if not self.busy and not self.state_commit_owned:
            return ''
        return self.update_status_text or ('Updating song…' if self._busy_kind=='analysis' else 'Checking saved grid…')

    @property
    def state_commit_owned(self):return getattr(self,'_state_commit_token',None) is not None

    @property
    def source_ack_pending(self):return bool(self._source_ack_tokens)

    def reserve_source_ack(self,token):self._source_ack_tokens.add(token)

    def release_source_ack(self,token):
        self._source_ack_tokens.discard(token);self.changed.emit()
        if not self.busy and not self.state_commit_owned:self.idle.emit()

    def source_ack_only(self,token):
        return (self._source_ack_tokens=={token} and not (self.busy or self.checking or self._cue_queue
            or self.grid_waiting or self.admission_paused or self.state_commit_owned or self.assignment_reserved
            or self.tag_ack_pending or self.tag_state_lane.pending or self.tag_state_lane.failed))

    def reserve_state_commit(self,token):
        if self._state_commit_token is not None or self.busy or self.checking:return False
        self._state_commit_token=token;self.changed.emit();return True

    def release_state_commit(self,token):
        if self._state_commit_token is not token:return False
        self._state_commit_token=None;self.changed.emit()
        if not self.busy:
            self.idle.emit()
            if not self._closing and not self.owner.stopping:self._start_next_cue()
        return True

    @property
    def update_status_text(self):
        """Accepted edit intents only; a worker owning the lane is not a save."""
        return self._update_status_text(include_metadata=True)

    @property
    def footer_status_text(self):
        """Routine metadata and canonical checkpoints stay in background controls."""
        return self._update_status_text(include_metadata=False)

    def _update_status_text(self, *, include_metadata):
        if self.tag_state_lane.error:
            return 'My Tags need attention — ' + self.tag_state_lane.error
        invalid = self.queue_error(presentation=True)
        if invalid:
            return invalid
        if self.pending and self.pending[0]['error']:
            return 'My Tags need attention — ' + self.pending[0]['error']
        if self._tag_ack_conflict and self._probe_error:
            return self._probe_error
        prep = getattr(self._tag_intent_owner, 'prep_controller', None)
        if prep is not None and hasattr(prep, 'save_error'):
            error = prep.save_error()
            if error:
                return 'Prep edits need attention: ' + error
        if self.prep_update_status.startswith('Prep edits need attention:'):
            return self.prep_update_status
        if include_metadata and self.state_commit_owned:return 'Saving song details…'
        if self.busy and self._busy_kind == 'analysis':
            return 'Updating song…'
        if self.busy and self._busy_kind == 'playlists':
            return 'Updating playlist…'
        if self.busy and self._busy_kind in ('removal', 'media'):
            return 'Updating library…'
        if include_metadata and self.busy and self._busy_kind == 'metadata':
            return 'Updating song details…'
        if self.busy and self._busy_kind == 'tags':
            return 'Updating My Tags…'
        if self.tag_state_lane.pending:
            return 'Saving My Tags…'
        if self.pending:
            return 'My Tags pending — quit rekordbox to save' if self._tag_waiting else 'Updating My Tags…'
        if self.busy and self._busy_kind == 'tag-definitions':
            return self.definition_update_status or 'Updating tags…'
        if self.busy and self._busy_kind == 'registration':
            return self.registration_update_status or 'Adding songs…'
        if self.busy and self._busy_kind == 'registration-cancel':
            return 'Cancelling pending imports…'
        if self._cue_queue and self.busy and self._busy_kind == 'cues':
            page = self._cue_queue[0].page
            return 'Updating hot cue…' if page == 'hot' else 'Updating memory cue…'
        if self.grid_update_status:
            return self.grid_update_status
        if self._cue_queue:
            page = self._cue_queue[0].page
            return 'Updating hot cue…' if page == 'hot' else 'Updating memory cue…'
        return (self.prep_update_status or self.playlist_update_status or self.definition_update_status
                or (self.metadata_update_status if include_metadata else '')
                or self.registration_update_status or self.analysis_update_status)

    @property
    def owned(self):
        return self._has_ownership()

    def _has_ownership(self,*,include_state_commit=True):
        return (self.busy or self.checking or bool(self._cue_queue) or self.grid_waiting
                or self.admission_paused or (include_state_commit and self.state_commit_owned) or self.source_ack_pending or self.tag_ack_pending
                or self.tag_state_lane.pending or bool(self.tag_state_lane.failed)
                or self.assignment_owned
                or bool(getattr(getattr(self._tag_intent_owner,'tag_definition_controller',None),
                                'publication_retry_pending',False)))

    def state_commit_only(self,token):
        """Read-only verification can recognize its own canonical interlock."""
        return bool(token is not None and self._state_commit_token is token
                    and not self.owner.pending and not self._has_ownership(include_state_commit=False))

    @property
    def source_job_owned(self):
        """Admission-only ownership for the selected fair source opportunity.

        General ownership still protects refresh/export/shutdown. Only this
        source controller's turn may pass deferred cue/grid logical holds;
        active work, recovery/prepared reservations and fresh guards remain.
        """
        if (self.busy or self.checking or self.admission_paused or self.state_commit_owned
                or self.source_ack_pending or self.tag_ack_pending):
            return True
        return bool(self.assignment_reserved or self._cue_queue or self.grid_waiting) and not self._fair_source_turn()

    def _fair_source_turn(self, kind=None):
        selected=getattr(self,'_analysis_fair_kind','')
        return bool(selected and (kind is None or selected==kind) and not self.prep_priority
                    and (self._ordinary_turn or getattr(self,'analysis_priority',lambda:False)())
                    and not self._analysis_blocks_source())

    def configure(self, lib, verified: bool):
        identity = (str(lib.source), lib.source_library_id) if lib else None
        store_identity = (identity, self.prep_repository) if lib else None
        if store_identity != self._store_identity:
            self._store = None
            self._store_identity = store_identity
            self._ready = not self._requires_authority
            self._probe_error = ""
            self._cue_store = None
            self._cue_store_identity = None
        self.lib = lib
        self.verified = verified
        from soundbox import rekordbox_metadata_field_store as metadata_fields
        native_verified=bool(lib and verified and lib.source_kind=='rekordbox-db')
        permission_identity = identity if native_verified else None
        if permission_identity != self._metadata_field_identity:
            self.metadata_permission_epoch = object()
            self._observed_native_version = None
            self._native_version_scope = None
            self._native_permission_candidate = None
        self._metadata_field_identity = permission_identity
        if self._native_permission_candidate is not None:
            from soundbox.native_permission_admission import refresh_native_permissions
            try:
                self._native_permission_candidate = refresh_native_permissions(
                    self.data_root, self._native_permission_candidate)
            except (OSError, ValueError, TypeError, RuntimeError, WriteProofError):
                self._native_permission_candidate = None
        self._metadata_field_authorities=(metadata_fields.load_authorities(self.data_root,lib.source,lib.source_library_id)
                                          if native_verified else {})
        self._metadata_profile_authorities = (
            metadata_fields.load_profile_authorities(self.data_root, lib.source, lib.source_library_id)
            if native_verified else {})
        from soundbox.rekordbox_metadata_store import load_authority as load_metadata_authority
        self._legacy_metadata_authority = (load_metadata_authority(self.data_root / 'rekordbox-metadata-authority.json',
            lib.source, lib.source_library_id) if native_verified else None)
        from .metadata_source_permissions import candidates
        self._metadata_save_candidates = (candidates(self.data_root, lib, self._metadata_profile_authorities)
                                           if native_verified else {})
        from soundbox.metadata_permission_lifecycle import capture_permission
        captures = {}
        for pair, authority in self._metadata_profile_authorities.items():
            try:
                captures[pair] = capture_permission(self.data_root, authority)
            except (OSError, ValueError, TypeError, RuntimeError, WriteProofError):
                continue  # Unproved revocation slots never disable ordinary browsing.
        self._metadata_permission_captures = captures
        if not self.busy:
            from .tag_assignment_intents import restore_request
            self._pending = (restore_request(self.pending[0]['request'])
                             if self.pending and not self.queue_error()
                             and not self.pending[0]['error']
                             and (str(lib.source),lib.source_library_id)==
                                 (self.pending[0]['source'],self.pending[0]['library_id']) else None) if lib else None
        if self._requires_authority:
            self._authority = (load_authority(self.data_root / 'rekordbox-tag-authority.json',
                               Path(lib.source), lib.source_library_id)
                               if lib and verified and lib.source_kind == 'rekordbox-db' else None)
        if self._requires_cue_authority:
            self._cue_authority = (load_cue_authority(self.data_root / 'rekordbox-cue-authority.json',
                                   Path(lib.source), lib.source_library_id)
                                   if lib and verified and lib.source_kind == 'rekordbox-db' else None)
            if self._cue_authority is not None:
                from soundbox.rekordbox_compatibility import native_versions_compatible
                if (self.observed_native_version is not None
                        and not native_versions_compatible(self._cue_authority.application_version,
                                                          self.observed_native_version)):
                    self._observed_native_version = None
                    self._native_version_scope = None
                QTimer.singleShot(0, self, self._prepare_native_version)
        if native_verified and self._production_source_observation:
            if self.observed_native_version is not None and self.native_version_reason():
                self._observed_native_version = None
                self._native_version_scope = None
            QTimer.singleShot(0, self, self._prepare_native_version)
        self.changed.emit()
        self._schedule_tag_intent()

    @property
    def observed_native_version(self):
        scope = (self._metadata_field_identity, self.metadata_permission_epoch)
        return self._observed_native_version if self._native_version_scope == scope else None

    def set_native_version_observation(self, identity, version, *, epoch=None):
        if (not self.verified or self.lib is None or self.lib.source_kind != 'rekordbox-db'
                or identity != self._metadata_field_identity
                or epoch is not None and epoch is not self.metadata_permission_epoch
                or type(version) is not str):
            return False
        self._observed_native_version = version
        self._native_version_scope = (identity, self.metadata_permission_epoch)
        self.changed.emit()
        return True

    def _prepare_native_version(self):
        """Prepare app-family availability before pad input, without gesture IO."""
        if (self.owner.stopping or self._closing or self._native_version_task is not None
                or self._metadata_field_identity is None or not self.verified
                or self.observed_native_version is not None):
            return
        from soundbox.rekordbox_installations import installed_version
        identity, epoch = self._metadata_field_identity, self.metadata_permission_epoch
        refresh_epoch = self._native_support_refresh_epoch
        lib = self.lib

        def observe():
            from soundbox.native_permission_admission import observe_native_permissions
            from soundbox.native_permission_catalog import DOMAINS
            from soundbox.native_permission_repository import authority_from_slot, capture_slot
            from soundbox.rekordbox_compatibility import is_rekordbox_6
            version = installed_version()
            candidate = None
            try:
                # Existing installations already have their domain checks. A
                # copied-source qualification is needed only for a missing grant.
                if (self._production_source_observation
                        and is_rekordbox_6(version) and any(authority_from_slot(capture_slot(
                        self.data_root, lib.source, lib.source_library_id, domain)) is None
                        for domain in DOMAINS)):
                    candidate = observe_native_permissions(self.data_root, lib.source,
                        lib.source_library_id, DOMAINS, guard=lambda: None)
            except (OSError, ValueError, TypeError, RuntimeError, WriteProofError):
                # Existing accepted grants retain their own readiness/recovery
                # path. A failed read observation cannot enable a new domain.
                pass
            return version, candidate

        worker = _TagTask(observe, operation='native-compatibility')
        self._native_version_task = worker

        def finished(task):
            self._native_version_task = None
            if self.owner.stopping or self._closing:
                return
            version, candidate = ('', None) if task.error else task.result
            accepted = (refresh_epoch is self._native_support_refresh_epoch
                and self.set_native_version_observation(identity, version, epoch=epoch))
            if accepted:
                self._native_permission_candidate = candidate
                if self._authority is None and not self.native_permission_reason('tags'):
                    self._ready = True
                self.changed.emit()
            if not accepted:
                QTimer.singleShot(0, self, self._prepare_native_version)

        self._start_source_task(worker, finished)

    def retry_native_support_after_refresh(self):
        """An explicit source refresh can retry an earlier failed observation."""
        if (not self._production_source_observation or not self.verified
                or self._native_permission_candidate is not None):
            return
        self._native_support_refresh_epoch = object()
        self._observed_native_version = None
        self._native_version_scope = None
        QTimer.singleShot(0, self, self._prepare_native_version)

    def native_version_reason(self):
        from soundbox.rekordbox_compatibility import is_rekordbox_6
        version = self.observed_native_version
        if version is None:
            return 'Checking rekordbox compatibility before library edits…'
        if not is_rekordbox_6(version):
            return 'Native editing requires a supported rekordbox 6 library; refresh after changing versions'
        return ''

    def native_permission_reason(self, domain, capability=None):
        from .native_permissions import reason
        return reason(self, domain, capability)

    def capture_native_permission_intent(self, lib, domains, selected_values):
        from .native_permissions import capture_intent
        return capture_intent(self, lib, domains, selected_values)

    def native_permission_intent_required(self, lib, domain):
        from .native_permissions import requires_intent
        return requires_intent(self, lib, domain)

    def cue_authority_reason(self):
        """Use the same family policy as the writer, with prepared source facts."""
        if not self._requires_cue_authority:
            return ''
        lib = self.lib
        authority = self._cue_authority
        if lib is None or not self.verified:
            return 'Cue editing is not enabled for this rekordbox library'
        if authority is None:
            return self.native_permission_reason('cues')
        if (authority.database, authority.library_id) != (str(lib.source), lib.source_library_id):
            return 'Cue editing is not enabled for this rekordbox library'
        version = self.observed_native_version
        if version is None:
            return 'Checking rekordbox compatibility before cue edits…'
        from soundbox.rekordbox_compatibility import native_versions_compatible
        if not native_versions_compatible(authority.application_version, version):
            return 'Cue editing requires a supported rekordbox 6 library; refresh after changing versions'
        return ''

    def readback_library(self, previous):
        """Fresh native musical state without repeating media resolution.

        Injected readers retain their source-path interface for isolated tests.
        Production callers share the complete metadata/tag/cue/smart reader.
        """
        if self._loader is not None:return self._loader(Path(previous.source))
        reader=getattr(self._tag_intent_owner,'native_reader',None)
        if reader is not None:return reader.read_metadata(previous)
        if self._requires_authority:
            raise RuntimeError('The background native reader is unavailable; restart SoundBox before retrying the saved edit')
        return rekordbox_db.load_metadata_readback(previous)

    def _checked_data_root(self):
        repository = self.prep_repository
        root = checked_root(repository, self._data_path) if repository is not None else self._data_path.resolve()
        if root != self.data_root:
            raise StateChangedError('Native writer directory changed')
        return root

    def _write_root(self, lib):
        root = self._checked_data_root()
        key = hashlib.sha256((str(lib.source) + '\0' + lib.source_library_id).encode()).hexdigest()[:24]
        return root / 'rekordbox_recovery' / 'tag-writes' / key

    def _start_source_task(self, worker, finished, *, priority=None):
        def completed(captured):
            if isinstance(captured.error, Exception):
                error = captured.error
                captured.error = str(error) or type(error).__name__
            captured.timing.acknowledge(finished, captured)
        self.owner.start(worker, completed, priority=priority)

    def _make_store(self, lib):
        authority = load_authority(self.data_root / 'rekordbox-tag-authority.json',
                                   Path(lib.source), lib.source_library_id)
        if authority is None:
            raise RuntimeError('Tag editing is not enabled for this rekordbox library')
        return LiveTagStore(authority, self._write_root(lib), repository=self.prep_repository)

    def metadata_fields_available(self, lib, names):
        """Prepared admission facts only; no source/config IO during a gesture."""
        if (not lib or lib is not self.lib or not self.verified
                or lib.source_kind != 'rekordbox-db'
                or self._metadata_field_identity != (str(lib.source), lib.source_library_id)):
            return False
        if type(names) is dict:
            return all((field, profile) in self.metadata_save_capabilities(lib)
                       for field, profile in names.items())
        if set(names) <= {'title', 'artist'} and self._legacy_metadata_authority is None:
            return set(names) <= {field for field, _profile in self.metadata_save_capabilities(lib)}
        return set(names) <= set(self._metadata_field_authorities)

    def metadata_save_capabilities(self, lib):
        if (lib is not self.lib or self.native_version_reason()
                or not self.metadata_profile_identity_current(lib)):
            return {}
        return {**self._metadata_save_candidates, **self._metadata_profile_authorities}

    def metadata_profile_identity_current(self, lib):
        return bool(lib and lib is self.lib and self.verified and lib.source_kind == 'rekordbox-db'
                    and self._metadata_field_identity == (str(lib.source), lib.source_library_id))

    def select_metadata_save_profiles(self, lib, track, names, capabilities):
        if not self.metadata_profile_identity_current(lib):
            raise WriteProofError('Refresh the native library before saving metadata')
        from .metadata_source_permissions import select_profiles
        return select_profiles(track, names, capabilities)

    def prepare_metadata_save_permissions(self, lib, save, *, area, guard):
        if not self.metadata_profile_identity_current(lib):
            raise WriteProofError('The selected metadata source changed')
        from soundbox import rekordbox_metadata_field_store as metadata_fields
        missing = tuple((row['field'], row['profile']) for row in save['fields']
            if metadata_fields.load_current_authority(self.data_root, lib.source, lib.source_library_id,
                row['field'], profile=row['profile']) is None)
        if missing:
            from soundbox.metadata_save_admission import prepare_save_permissions
            prepare_save_permissions(self.data_root, lib.source, lib.source_library_id, missing,
                                     area=area, guard=guard)

    def make_metadata_field_store(self, lib, field):
        """Fresh permission and physical-source guards belong on the worker."""
        if lib is not self.lib or not self.metadata_fields_available(lib,(field,)):
            raise WriteProofError('Refresh the native library before saving metadata')
        root = self._checked_data_root()
        from soundbox import rekordbox_metadata_field_store as metadata_fields
        authority=metadata_fields.load_current_authority(root,
                                               lib.source,lib.source_library_id,field)
        if authority is None:raise WriteProofError('Saving this field is unavailable for this library')
        return metadata_fields.SourceMetadataFieldStore(authority, root, require_queue=True)

    def metadata_profile_capabilities(self, lib):
        """Return prepared exact-pair permissions without gesture-time IO."""
        if (not lib or lib is not self.lib or not self.verified
                or lib.source_kind != 'rekordbox-db'
                or self._metadata_field_identity != (str(lib.source), lib.source_library_id)):
            return {}
        return dict(self._metadata_profile_authorities)

    def metadata_permission_capture(self, lib, field, profile):
        """Prepared exact slot ownership; never recapture a newer gesture's grant."""
        if (field, profile) not in self.metadata_profile_capabilities(lib):
            return None
        return self._metadata_permission_captures.get((field, profile))

    def make_metadata_profile_store(self, lib, field, *, profile):
        """Reload the requested profile's permission on the source worker."""
        if not self.metadata_profile_identity_current(lib):
            raise WriteProofError('Refresh the native library before saving this metadata profile')
        root = self._checked_data_root()
        from soundbox import rekordbox_metadata_field_store as metadata_fields
        authority = metadata_fields.load_current_authority(
            root,
            lib.source, lib.source_library_id, field, profile=profile)
        if authority is None:
            raise WriteProofError('Saving this metadata profile is unavailable for this library')
        return metadata_fields.SourceMetadataFieldStore(authority, root, require_queue=True)

    @property
    def prep_repository(self):
        return getattr(self._tag_intent_owner, '_state_repository', None)

    def _make_cue_store(self, lib, track_id):
        authority = load_cue_authority(self.data_root / 'rekordbox-cue-authority.json',
                                       Path(lib.source), lib.source_library_id)
        if authority is None:
            raise RuntimeError('Cue editing is not enabled for this rekordbox library')
        return PilotCueStore(authority.bind(track_id), self._write_root(lib), repository=self.prep_repository)

    def _recover_pending(self, lib):
        root = self._write_root(lib)
        journal = root / 'transaction.json'
        try:
            journal.lstat()
        except FileNotFoundError:
            payloads = root / 'grid-transaction'
            try:
                payloads.lstat()
            except FileNotFoundError:
                return
            # A crash can leave only verified private retirement after the
            # common journal was removed. The grid store owns that cleanup.
            receipt = current_receipt(root, 'grid')
            _regular(receipt)
            record = json.loads(receipt.read_bytes())
            authority = load_grid_authority(self.data_root / 'rekordbox-grid-authority.json',
                                            Path(lib.source), lib.source_library_id)
            if authority is None or record.get('format') != 'soundbox-native-grid-v1':
                raise RuntimeError('Unrecognized grid retirement; evidence preserved')
            PilotGridStore(authority.bind(record['track_id'], record['request']['track_uuid']),
                           root).recover()
            return
        _regular(journal)
        record = json.loads(journal.read_bytes())
        if record.get('format') == 'soundbox-native-cues-v1':
            # The accepted library permission may bind the previous operation's
            # target even if a different track is now loaded. Its store still
            # verifies the complete journal/baseline before SQLite recovery.
            self._cue_store_factory(lib, record['track_id']).snapshot()
        elif record.get('format') == 'soundbox-native-mytag-v1':
            self._store_factory(lib).check_ready()
        elif record.get('format') == 'soundbox-native-tag-definitions-v1':
            from soundbox.rekordbox_tag_definitions import TagDefinitionStore, load_authority as definition_authority
            authority = definition_authority(self.data_root / 'rekordbox-tag-definition-authority.json',
                                             Path(lib.source), lib.source_library_id)
            if authority is None:
                raise RuntimeError('Tag creation recovery needs its accepted library authority; evidence preserved')
            TagDefinitionStore(authority, root).recover()
        elif record.get('format') == 'soundbox-native-tag-definition-delete-v1':
            from soundbox.rekordbox_tag_definitions import TagDeletionStore, load_deletion_authority
            authority = load_deletion_authority(self.data_root / 'rekordbox-tag-definition-delete-authority.json',
                                                Path(lib.source), lib.source_library_id)
            if authority is None:
                raise RuntimeError('Tag deletion recovery needs its accepted library authority; evidence preserved')
            TagDeletionStore(authority, root).recover()
        elif record.get('format') == 'soundbox-native-tag-definition-rename-v1':
            from soundbox.rekordbox_tag_rename import TagRenameStore,load_authority as rename_authority,AUTHORITY_FILE
            authority=rename_authority(self.data_root/AUTHORITY_FILE,Path(lib.source),lib.source_library_id)
            if authority is None:
                raise RuntimeError('Tag rename recovery needs its separately accepted library authority; evidence preserved')
            TagRenameStore(authority,root).recover()
        elif record.get('format') == 'soundbox-native-tag-order-v1':
            from soundbox.rekordbox_tag_order import TagOrderStore, load_authority as order_authority
            authority = order_authority(self.data_root / 'rekordbox-tag-order-authority.json',
                                        Path(lib.source), lib.source_library_id)
            if authority is None:
                raise RuntimeError('Tag order recovery needs its separately accepted library authority; evidence preserved')
            TagOrderStore(authority, root).recover()
        elif record.get('format') in ('soundbox-native-metadata-v1', 'soundbox-native-metadata-batch-v1'):
            from soundbox.rekordbox_metadata_store import SourceMetadataStore, load_authority as metadata_authority
            authority = metadata_authority(self.data_root / 'rekordbox-metadata-authority.json',
                                           Path(lib.source), lib.source_library_id)
            if authority is None:
                raise RuntimeError('Metadata recovery needs its accepted library authority; evidence preserved')
            SourceMetadataStore(authority, self.data_root, require_queue=True).recover()
        elif record.get('format') in ('soundbox-native-metadata-field-v1', 'soundbox-native-metadata-field-v2',
                                     'soundbox-native-metadata-field-v3', 'soundbox-native-metadata-field-v4',
                                     'soundbox-native-metadata-field-v5'):
            from soundbox import rekordbox_metadata_field_store as metadata_fields
            request = record.get('request')
            if type(request) is not dict:
                raise RuntimeError('Invalid metadata field recovery; evidence preserved')
            field = request.get('field')
            try:
                profile = metadata_fields.request_profile(request)
                expected_format = metadata_fields.profile_formats(profile)[0]
                if record['format'] != expected_format or record.get('profile') != profile:
                    raise WriteProofError('Metadata recovery request and journal profiles differ')
                authority = metadata_fields.load_current_authority(
                    self.data_root,
                    lib.source, lib.source_library_id, field, profile=profile)
            except WriteProofError:
                authority = None
            if authority is None:
                raise RuntimeError('Metadata field recovery needs its separately accepted field authority; evidence preserved')
            metadata_fields.SourceMetadataFieldStore(authority, self.data_root, require_queue=True).recover()
        elif record.get('format') == 'soundbox-native-playlists-v1':
            from soundbox.rekordbox_playlist_store import PlaylistStore, load_authority as load_playlist_authority
            authority = load_playlist_authority(self.data_root/'rekordbox-playlist-authority.json',
                                                Path(lib.source),lib.source_library_id)
            if authority is None:
                raise RuntimeError('Playlist recovery has no accepted library permission; evidence preserved')
            PlaylistStore(authority,root).recover()
        elif record.get('format') == 'soundbox-native-grid-v1':
            authority = load_grid_authority(self.data_root / 'rekordbox-grid-authority.json',
                                            Path(lib.source), lib.source_library_id)
            if authority is None:
                raise RuntimeError('Grid recovery has no accepted library permission; evidence preserved')
            PilotGridStore(authority.bind(record['track_id'], record['request']['track_uuid']),
                           self._write_root(lib)).recover()
        elif record.get('format') == 'soundbox-native-registration-v1':
            from soundbox.rekordbox_registration_store import RegistrationStore, load_authority as load_registration_authority
            authority = load_registration_authority(self.data_root/'rekordbox-registration-authority.json',
                                                    Path(lib.source),lib.source_library_id)
            if authority is None:
                raise RuntimeError('Registration recovery has no accepted library permission; evidence preserved')
            RegistrationStore(authority,root).recover()
        elif record.get('format') == 'soundbox-native-analysis-v1':
            from soundbox.rekordbox_analysis_store import AnalysisStore, load_authority as analysis_authority
            authority=analysis_authority(self.data_root/'rekordbox-analysis-authority.json',lib.source,lib.source_library_id)
            if authority is None:raise RuntimeError('Analysis recovery has no accepted library permission')
            AnalysisStore(authority,record['plan_folder']).recover()
        elif record.get('format') == 'soundbox-native-cbr-analysis-v1':
            from soundbox.rekordbox_cbr_analysis_store import CBRAnalysisStore, load_authority as cbr_authority
            authority=cbr_authority(self.data_root/'rekordbox-cbr-analysis-authority.json',lib.source,lib.source_library_id)
            if authority is None:
                raise RuntimeError('CBR analysis recovery has no accepted library permission; evidence preserved')
            CBRAnalysisStore(authority,record['plan_folder']).recover()
        elif record.get('format') == 'soundbox-native-removal-v1':
            from soundbox.rekordbox_removal_store import RemovalStore,load_authority as removal_authority
            authority=removal_authority(self.data_root/'rekordbox-removal-authority.json',lib.source,lib.source_library_id)
            if authority is None:raise RuntimeError('Collection-deletion recovery has no accepted library permission')
            RemovalStore(authority,self.data_root).recover()
        elif record.get('format') == 'soundbox-native-media-conversion-v1':
            raise RuntimeError('Interrupted audio conversion needs attention; originals and journal preserved')
        elif record.get('format') == 'soundbox-native-media-locator-v1':
            from soundbox.rekordbox_locator_store import LocatorStore,load_authority as locator_authority
            authority=locator_authority(self.data_root/'rekordbox-media-locator-authority.json',lib.source,lib.source_library_id)
            if authority is None:raise RuntimeError('Media locator recovery has no matching permission')
            LocatorStore(authority,self.data_root).recover()
        else:
            raise RuntimeError('Unrecognized rekordbox recovery state; evidence preserved')

    def recover_before_read(self, source):
        """Use an already-provisioned authority, never cache/source selection.

        Startup can have no verified library yet. A previous authorized
        transaction still needs exact recovery before copying dirty DB pages.
        This runs in the serialized source-refresh worker, not the GUI thread.
        """
        from soundbox.rekordbox_playlist_store import load_authority as load_playlist_authority
        from soundbox.rekordbox_registration_store import load_authority as load_registration_authority
        from soundbox.rekordbox_removal_store import load_authority as load_removal_authority
        from soundbox.rekordbox_analysis_store import load_authority as load_analysis_authority
        from soundbox.rekordbox_cbr_analysis_store import load_authority as load_cbr_authority
        from soundbox.rekordbox_tag_definitions import load_authority as load_definition_authority, load_deletion_authority
        from soundbox.rekordbox_tag_rename import load_authority as load_rename_authority,AUTHORITY_FILE as RENAME_AUTHORITY_FILE
        from soundbox.rekordbox_tag_order import load_authority as load_order_authority
        from soundbox.rekordbox_metadata_store import load_authority as load_metadata_authority, _read_json
        from soundbox import rekordbox_metadata_field_store as metadata_fields
        from soundbox.media_conversion_store import load_authority as load_conversion_authority
        from soundbox.rekordbox_locator_store import load_authority as load_locator_authority
        from soundbox.native_recovery_scope import pending_read_scopes
        source = Path(source)
        recovered = set()
        # Journal scope can survive removal of every permission/queued intent.
        # It routes only the original spelling; domain recovery reloads its grant.
        for scope in pending_read_scopes(source, self.data_root):
            self._recover_pending(SimpleNamespace(source=source, source_library_id=scope.library_id))
            recovered.add(scope.library_id)
        for filename, loader in (('rekordbox-cue-authority.json', load_cue_authority),
                                 ('rekordbox-tag-authority.json', load_authority),
                                 ('rekordbox-tag-definition-authority.json', load_definition_authority),
                                 ('rekordbox-tag-definition-delete-authority.json', load_deletion_authority),
                                 (RENAME_AUTHORITY_FILE,load_rename_authority),
                                 ('rekordbox-tag-order-authority.json',load_order_authority),
                                 ('rekordbox-metadata-authority.json', load_metadata_authority),
                                 ('rekordbox-grid-authority.json', load_grid_authority),
                                 ('rekordbox-playlist-authority.json', load_playlist_authority),
                                 ('rekordbox-registration-authority.json', load_registration_authority),
                                 ('rekordbox-removal-authority.json', load_removal_authority),
                                 ('rekordbox-media-conversion-authority.json', load_conversion_authority),
                                 ('rekordbox-media-locator-authority.json', load_locator_authority),
                                 ('rekordbox-analysis-authority.json', load_analysis_authority),
                                 ('rekordbox-cbr-analysis-authority.json', load_cbr_authority),
                                 *((metadata_fields.authority_filename(field, profile=profile),
                                    lambda path, source, library_id, field=field, profile=profile:
                                    metadata_fields.load_authority(path, source, library_id, field, profile=profile))
                                   for field, profile in metadata_fields.PROFILE_PAIRS)):
            path = self.data_root / filename
            if not path.exists() and not path.is_symlink():
                continue
            try:
                data = _read_json(path,65536)
                authority = loader(path, source, data.get('library_id', ''))
            except (OSError, ValueError, TypeError, AttributeError, WriteProofError):
                continue  # invalid permission disables writing, not ordinary browsing
            if authority is not None and authority.library_id not in recovered:
                self._recover_pending(SimpleNamespace(source=source, source_library_id=authority.library_id))
                recovered.add(authority.library_id)
        # A durable whole Save can identify its pending recovery root even if
        # its permission was removed. It grants no recovery/write authority:
        # the domain dispatcher must still load that journal's own permission.
        from .metadata_controller import KEY
        from . import metadata_save_controller
        settings=getattr(getattr(self,'_tag_intent_owner',None),'settings',{})
        for job in settings.get(KEY,[]):
            if (not metadata_save_controller.is_save(job) or job.get('source')!=str(source)
                    or job.get('library_id') in recovered):continue
            metadata_save_controller.validate_job(job)
            self._recover_pending(SimpleNamespace(source=source,source_library_id=job['library_id']))
            recovered.add(job['library_id'])

    def reason(self, selected_ids) -> str:
        invalid = self.queue_error(presentation=True)
        if invalid:
            return invalid
        asynchronous = self.tag_state_lane.enabled
        if self.tag_state_lane.error:return 'My Tag save needs attention — ' + self.tag_state_lane.error
        if self.pending and (not asynchronous or self.pending[0]['error'] or self._tag_ack_conflict):
            return self.pending[0]['error'] or self._probe_error or 'Updating My Tags…'
        if asynchronous and self.tag_state_lane.full:
            return 'Wait for pending tag changes to finish'
        if not asynchronous and self._analysis_blocks_source():return 'Analyzing audio before database updates…'
        if not asynchronous and self.prep_priority:return 'Confirming cue/grid saves…'
        if self.admission_paused or not asynchronous and self.state_commit_owned:return 'Finishing a library save…'
        if self.owner.stopping or self._closing:
            return 'Finishing tag work…'
        if self.busy and not asynchronous:
            return self.status_text
        if self.checking and not asynchronous:
            return 'Checking tag editing…'
        lib = self.lib
        if not lib or lib.source_kind != 'rekordbox-db' or not self.verified or not lib.source_library_id:
            return 'Refresh a rekordbox database to edit its tags'
        if not selected_ids:
            return 'Select tracks to edit tags'
        if self._requires_authority and self._authority is None:
            reason = self.native_permission_reason('tags')
            if reason:
                return reason
        if self._requires_authority and self._tag_intent_owner is None:
            return 'Tag editing requires its durable application owner'
        if any((t := lib.tracks_by_id.get(tid)) is None or t.imported or not t.source_uuid
               or t.source_tag_ids is None for tid in selected_ids):
            return 'Select only tracks from this rekordbox library'
        if not self._ready:
            return self._probe_error or 'Open My Tags to check editing availability'
        return ''

    def probe(self):
        if self._analysis_blocks_source():return
        if (self.source_ack_pending or self.assignment_reserved or self.owner.stopping
                or self._closing or self.busy or self.checking or self.admission_paused
                or self.state_commit_owned or self.lib is None
                or not self.verified or self.lib.source_kind != 'rekordbox-db'
                or (self._requires_authority and self._authority is None)):
            return
        self._source_admitted()
        self.checking = True
        self._probe_error = ""
        lib, identity = self.lib, self._store_identity

        def check():
            self._recover_pending(lib)
            store = self._store or self._store_factory(lib)
            store.check_ready()
            return store

        def finished(worker):
            self.checking = False
            if self.owner.stopping:
                return
            if identity == self._store_identity:
                self._probe_error = worker.error
                self._ready = not worker.error
                if self._ready:
                    self._store = worker.result
            self.changed.emit()
            if self._cue_queue and not self.prep_priority:self._start_next_cue()
            self.idle.emit()

        self.changed.emit()
        worker = _TagTask(check)
        self._start_source_task(worker, finished)

    def selected_tags(self, ids, *, for_display=False):
        lib = self.lib
        if not lib or not ids:
            return []
        result = []
        requests = ([restore_request(job['request']) for job in self.pending
                     if self._tag_source_current(job)] if self._tag_intent_owner is not None
                    and not self.queue_error(presentation=for_display) else [self._pending] if self._pending else [])
        requests.extend(self.tag_state_lane.requests())
        projected = {}
        for request in requests:
            for target in request.tracks:
                projected.setdefault((target.track_id, target.source_uuid), []).append((request.tag_id, request.present))
        # A busy Select All can otherwise allocate a set for every song.
        # Share only immutable display values within this one projection.
        if for_display and not projected:
            memberships = {(): frozenset()}
            tracks = lib.tracks_by_id
            for tid in ids:
                track = tracks.get(tid)
                if track is None or track.source_tag_ids is None:
                    return []
                key = tuple(track.source_tag_ids)
                assigned = memberships.get(key)
                if assigned is None:
                    assigned = memberships[key] = frozenset(key)
                result.append(assigned)
            return result
        for tid in ids:
            track = lib.tracks_by_id.get(tid)
            if track is None or track.source_tag_ids is None:
                return []
            tags = set(track.source_tag_ids)
            for tag_id, present in projected.get((track.native_id, track.source_uuid), ()):
                if present:tags.add(tag_id)
                else:tags.discard(tag_id)
            result.append(tags)
        return result

    def request(self, selected_ids, tag_id: str, present: bool) -> bool:
        self.cancel_quit()
        if type(present) is not bool:return False
        ids = tuple(selected_ids)
        if self.reason(ids):
            return False
        lib = self.lib
        definitions=getattr(self._tag_intent_owner,'tag_definition_controller',None)
        available=getattr(definitions,'available_tags',None)
        tags=available(lib.source_tags) if callable(available) else lib.source_tags
        tag = next((tag for tag in tags if tag.tag_id == tag_id), None)
        if tag is None or not tag.source_uuid:
            return False
        rename_reason=getattr(definitions,'assignment_reason',None)
        if callable(rename_reason) and rename_reason(tag.tag_id,tag.source_uuid):
            self.changed.emit();return False
        targets = {}
        for tid, assigned in zip(ids, self.selected_tags(ids)):
            track = lib.tracks_by_id[tid]
            target = SelectedTagTrack(track.native_id, track.source_uuid, tag_id in assigned)
            if target.track_id in targets and targets[target.track_id] != target:
                return False
            targets[target.track_id] = target
        request = TagWriteRequest(lib.source_library_id, tuple(targets.values()), tag_id, tag.source_uuid,
                                  bool(present), tag.name, self.new_operation_id() if self._tag_intent_owner else '')
        if self._tag_intent_owner is not None:
            assignment = smart_playlist_order.capture(lib, list(ids), tag_id, present)
            return self._queue_tag_request(request, assignment, ids)
        self._pending = request
        return self._start_tag_request(lib, request, self._finish)

    def _start_tag_request(self, lib, request, finished):
        self._source_admitted()
        admitted_at=now();self.busy = True
        self._busy_kind = 'tags'
        self._pending = request
        self.changed.emit()
        captured = self._tag_recency_assignment
        assignment = self._tag_recency_assignments.get(request.operation_id,
            captured[1] if captured is not None and captured[0] == request.operation_id else None)
        durable_ack = self.durable_assignment_ack
        permission = None
        if (self._requires_authority and self._tag_intent_owner is not None
                and self.native_permission_intent_required(lib, 'tags')):
            from .tag_assignment_intents import KEY
            permission = self.capture_native_permission_intent(lib, ('tags',),
                {('settings', KEY): self.pending})

        def save():
            if permission is not None:
                try:
                    permission()
                except VerificationChanged:
                    return dict(waiting=True)
                except StateChangedError:
                    return dict(permission_attention=True)
            with phase('recovery'):
                self._recover_pending(lib)
            with phase('selected_paths'):
                native_ids = {target.track_id for target in request.tracks}
                for track in lib.tracks_by_id.values():
                    if track.native_id in native_ids:validate_track_path(track)
            with phase('store'):
                if self._store is None:
                    self._store = self._store_factory(lib)
            with phase('apply_tags'):
                try:changed = self._store.apply(request)
                except WriteProofError as exc:
                    if self._tag_intent_owner and str(exc) == 'Close rekordbox and its background agent before editing':
                        return dict(waiting=True)
                    raise
            with phase('refresh_library'):
                library = self.readback_library(lib)
                if not verified_readback(library, str(lib.source), request):
                    raise WriteProofError('My Tag source readback differs from the saved intention; retry to reconcile')
                if durable_ack:
                    tickets = ()
                    if changed and isinstance(self._store, LiveTagStore) and request.operation_id:
                        tickets = edit_acks(self._store.root, Path(lib.source), lib.source_library_id,
                                            asdict(request), kind='tag_assignment')
                    return _VerifiedTagReadback(library, str(lib.source), request,
                                                smart_playlist_order.prepare(assignment, library), tickets)
                return library

        # The direct API has no preceding durable FIFO. A restored intention's
        # monotonic enqueue time is unknown and must not be invented.
        worker = _TagTask(save, operation='tags',admitted_at=admitted_at,
                          enqueued_at=admitted_at if self._tag_intent_owner is None else None)
        self._start_source_task(worker, finished)
        return True

    def cue_reason(self, track_id) -> str:
        if self.prep_priority or self.busy and self._busy_kind == 'prep':
            return 'Confirming cue/grid saves…'
        if self.admission_paused or self.state_commit_owned:return 'Finishing a library save…'
        if self.owner.stopping or self._closing:
            return 'Finishing library edits…'
        lib = self.lib
        if not lib or not self.verified or lib.source_kind != 'rekordbox-db':
            return 'Refresh a rekordbox database to edit cues'
        authority_reason = self.cue_authority_reason()
        if authority_reason:
            return authority_reason
        track = lib.tracks_by_id.get(track_id)
        if (not track or track.imported or not track.source_uuid or track.source_cues is None
                or not track.source_cue_revision):
            return 'Cue editing is unavailable for this track; refresh the library if needed'
        return ''

    def request_cue(self, track_id, page, slot, operation, position_ms=None):
        if self.cue_reason(track_id):
            return False
        track = self.lib.tracks_by_id[track_id]
        intent = intent_for(track, overlay(track, self._cue_queue, self._cue_aliases),
                            page, slot, operation, position_ms)
        if intent is None:
            return False
        self._cue_queue.append(intent)
        # Publish only the small deck overlay. The authoritative Library/cache
        # stays unchanged until independent source read-back succeeds.
        self.cue_changed.emit(track_id)
        if not self.busy and not self.checking and not self.prep_priority:
            self._start_next_cue()
        return True

    def session_cues(self, track_id):
        track = self.lib.tracks_by_id.get(track_id) if self.lib else None
        if track is None or track.source_cues is None:
            return None
        if not any(i.track_id == track_id for i in self._cue_queue):
            return track.source_cues
        return display(overlay(track, self._cue_queue, self._cue_aliases))

    def run_grid_job(self, callback, finished) -> bool:
        if self.prep_priority:return False
        return self._run_source_job('grid',callback,finished)

    def run_prep_job(self, callback, finished) -> bool:
        if not self.prep_priority and (self._cue_queue or self.grid_waiting) and not self._fair_source_turn('prep'):return False
        return self._run_source_job('prep', callback, finished)

    def run_playlist_job(self, callback, finished) -> bool:
        if self.prep_priority or (self._cue_queue or self.grid_waiting) and not self._fair_source_turn('playlists'):
            return False
        return self._run_source_job('playlists',callback,finished)

    def run_analysis_job(self, callback, finished, *, targets=()):
        if self.prep_priority:
            return False
        if self.foreground_waiting or self._cue_queue or self.grid_waiting:
            if not self._fair_source_turn('analysis'):
                return False
        if self.foreground_waiting:
            removal = getattr(self._tag_intent_owner, 'removal_controller', None)
            if not removal or not removal.independent_targets(targets):
                return False
        return self._run_source_job('analysis',callback,finished)

    def removal_turn_ready(self,token):
        """A prepared removal keeps its source turn while new edits queue."""
        return bool(token is not None and self._source_ack_tokens=={token}
                    and not (self.busy or self.checking or self.admission_paused
                             or self.state_commit_owned or self.assignment_reserved
                             or self.tag_ack_pending or self.owner.stopping or self._closing))

    def run_removal_job(self,callback,finished,*,source_ack_token=None):
        if source_ack_token is not None:
            if not self.removal_turn_ready(source_ack_token):
                return False
        elif self.prep_priority:
            return False
        elif (self._cue_queue or self.grid_waiting) and not self._fair_source_turn('removal'):
            return False
        return self._run_source_job('removal',callback,finished,source_ack_token=source_ack_token)

    def run_media_job(self,callback,finished):
        if (self.foreground_waiting or self.prep_priority
                or (self._cue_queue or self.grid_waiting) and not self._fair_source_turn('media')):return False
        return self._run_source_job('media',callback,finished)

    def run_registration_job(self, callback, finished, *, cancelling=False) -> bool:
        if (not getattr(self, 'analysis_priority', lambda: False)()
                and (self.prep_priority or self._cue_queue or self.grid_waiting)
                and not self._fair_source_turn('registration')):
            return False
        return self._run_source_job('registration-cancel' if cancelling else 'registration',callback,finished)

    def _run_source_job(self, kind, callback, finished, *, source_ack_token=None) -> bool:
        """Grid work uses this same worker lane and finished/join ownership."""
        removal_turn=(kind=='removal' and source_ack_token is not None
                      and self.removal_turn_ready(source_ack_token))
        metadata_turn=(kind=='metadata' and source_ack_token is not None
                       and self._source_ack_tokens=={source_ack_token})
        if kind=='removal' and source_ack_token is not None and not removal_turn:
            return False
        if self.tag_ack_pending:
            return False
        # The assignment pump itself yields to prepared prep. Its queue
        # reservation cannot also deny the turn that releases that wait.
        reserved_prep = kind == 'prep' and self.prep_priority
        if self.assignment_reserved and not (reserved_prep or self._fair_source_turn(kind)):
            return False
        if self.source_ack_pending and not (metadata_turn or removal_turn):
            return False
        # Finish the frozen removal before newly queued analysis changes source.
        if (kind not in ('registration', 'registration-cancel', 'analysis')
                and not removal_turn and self._analysis_blocks_source()):
            return False
        if self.busy or self.checking or self.admission_paused or self.state_commit_owned or self.owner.stopping or self._closing:
            return False
        self._source_admitted()
        admitted_at=now();self.busy = True
        self._busy_kind = kind
        self.changed.emit()

        def completed(worker):
            self.busy = False
            self._busy_kind = ''
            try:
                finished(worker)
            finally:
                if self._cue_queue and not self.busy and not self.state_commit_owned and not self.prep_priority:
                    self._start_next_cue()
                self.changed.emit()
                if not self.busy and not self.state_commit_owned:
                    self.idle.emit()

        worker = _TagTask(callback, operation=kind,admitted_at=admitted_at)
        priority = QThread.LowPriority if kind in ('playlists','analysis','registration','media') else QThread.InheritPriority
        self._start_source_task(worker, completed, priority=priority)
        return True

    def _start_next_cue(self):
        if self.assignment_reserved or self.source_ack_pending:return
        if self.busy or self.checking or self.admission_paused or self.state_commit_owned or self.prep_priority or self.owner.stopping:return
        if self._analysis_blocks_source():
            QTimer.singleShot(500, self, self._start_next_cue)
            return
        if not self._cue_queue:return
        intent = self._cue_queue[0]
        lib, track_id = self.lib, intent.track_id
        track = lib.tracks_by_id[track_id]
        identity = (str(lib.source), lib.source_library_id, track_id)
        key = self._cue_aliases.get(intent.key, intent.key)
        ref = next((r for r in track.source_cue_refs if native_key(r) == key), None)
        slot = intent.slot
        if intent.operation == 'delete' and ref is not None:
            slot = ref['slot']
        elif intent.page == 'memory' and intent.operation == 'add':
            slot = sum(r['kind'] == 'memory' for r in track.source_cue_refs)
        request = CueEdit(track.native_id, intent.track_uuid, track.source_cue_revision,
                          intent.page, slot, intent.operation, intent.position_ms,
                          ref['id'] if ref else '', ref['uuid'] if ref else '')
        self._source_admitted()
        self.busy = True
        self._busy_kind = 'cues'
        self._pending_cue = (identity, request)
        self.changed.emit()

        def save():
            if track.source_uuid != intent.track_uuid or str(track.path) != intent.path:
                raise RuntimeError('Cue source changed before saving; refresh the library')
            if intent.operation == 'delete' and ref is None:
                raise RuntimeError('Cue identity changed before deletion; refresh the library')
            validate_track_path(track)
            self._recover_pending(lib)
            if self._cue_store_identity != identity:
                self._cue_store = self._cue_store_factory(lib, track.native_id)
                self._cue_store_identity = identity
            self._cue_store.apply(request)
            snapshot = self._cue_store.snapshot()
            if (snapshot.track['ID'] != request.track_id or snapshot.track['UUID'] != request.track_uuid
                    or snapshot.track['FolderPath'] != str(track.native_path)):
                raise RuntimeError('Cue source changed during read-back; refresh the library')
            return rekordbox_db.cue_snapshot_fields(snapshot)

        worker = _TagTask(save, operation='cues')
        self._start_source_task(worker, self._finish_cue)

    def _analysis_blocks_source(self):
        gate = getattr(self, 'analysis_admission', None)
        return bool((gate or getattr(self, 'analysis_priority', lambda: False))())

    def _source_admitted(self):
        getattr(self, 'source_admitted', lambda: None)()

    def _finish_cue(self, worker):
        identity, request = self._pending_cue
        intent = self._cue_queue[0]
        self.last_operation = 'cues'
        lib = self.lib
        logical_id = intent.track_id
        track = lib.tracks_by_id.get(logical_id) if lib else None
        if (not worker.error and (not lib
                or (str(lib.source), lib.source_library_id, logical_id) != identity
                or not track or track.native_id != request.track_id or track.source_uuid != request.track_uuid
                or track.source_cue_revision != request.revision)):
            worker.error = 'Cue source changed while saving; refresh the library'
        if not worker.error:
            edited = replace(track, **worker.result)
            if intent.operation == 'add':
                old_keys = {native_key(r) for r in track.source_cue_refs}
                added = [r for r in edited.source_cue_refs if native_key(r) not in old_keys]
                if len(added) == 1:
                    self._cue_aliases[intent.key] = native_key(added[0])
                else:
                    worker.error = 'Cue read-back did not identify the new cue; refresh the library'
            # Even a bad post-save identity must reconcile to the verified DB,
            # never replay this potentially committed mutation blindly.
            self.lib = replace(lib, tracks_by_id={**lib.tracks_by_id, logical_id: edited})
        changed_tracks = {i.track_id for i in self._cue_queue}
        self._cue_queue.pop(0)
        self._pending_cue = None
        self.busy = False
        self._busy_kind = ''
        if worker.error:
            self._cue_queue.clear()
            self._ready = False
            self._probe_error = worker.error
        if self._cue_queue:
            if not self.prep_priority:self._start_next_cue()
        else:
            self._cue_aliases.clear()
        for track_id in changed_tracks:
            self.cue_changed.emit(track_id)
        if not worker.error:
            self.cue_saved.emit(self.lib, logical_id)
        if not self._cue_queue:
            self.changed.emit()
            if worker.error:
                self.failed.emit(worker.error)
            self.idle.emit()

    def _finish(self, worker):
        self.last_operation = self._busy_kind or 'tags'
        self.busy = False
        self._busy_kind = ''
        self._pending = None
        if not self.owner.stopping:
            if worker.error:
                self._ready = False
                self._probe_error = worker.error
                self.failed.emit(worker.error)
            else:
                with phase('publish_library'):
                    self.saved.emit(worker.result)
            self.changed.emit()
        if self._cue_queue and not self.prep_priority and not self.busy:self._start_next_cue()
        self.idle.emit()

    def shutdown(self):
        # Close admission, but finish every accepted session edit in order.
        # Keep Qt dispatching so retirement can start the next queued write.
        self._closing = True
        self._tag_timer.stop()
        self.tag_state_lane.drain()
        loop = QEventLoop()
        self.idle.connect(loop.quit)
        try:
            while self.busy or self.checking or self.tag_ack_pending:
                loop.exec(QEventLoop.ExcludeUserInputEvents)
        finally:
            self.idle.disconnect(loop.quit)
        self.owner.drain()

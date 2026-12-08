"""Bind permission revocation to the application's existing source/save owners."""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from soundbox.rekordbox_write import RecoveryRequired, WriteProofError

from .metadata_controller import ACKS, KEY
from .metadata_permission_controller import PermissionDrainStatus
from . import metadata_save_controller


@dataclass(frozen=True)
class PermissionOwner:
    source: str
    library_id: str
    source_epoch: object
    repository: object
    repository_generation: object
    area_generation: object


class MetadataPermissionWindowHost:
    """Composition adapter; permissions never become canonical musical state."""

    def __init__(self, window):
        self.window = window
        self.data_root = Path(window.tag_controller.data_root)

    def capture_permission_owner(self):
        window = self.window
        tags = window.tag_controller
        library = window.lib
        repository = getattr(window, '_state_repository', None)
        if (library is None or library.source_kind != 'rekordbox-db'
                or not tags.verified or repository is None
                or not repository.writable or window._shutting_down or window._state_maintenance
                or tags._metadata_field_identity != (str(library.source), library.source_library_id)):
            return None
        return PermissionOwner(str(library.source), library.source_library_id,
            tags.metadata_permission_epoch, repository, repository.generation,
            repository.area.generation)

    def permission_owner_current(self, owner):
        current = self.capture_permission_owner()
        return (type(owner) is PermissionOwner and current is not None
                and current.source == owner.source and current.library_id == owner.library_id
                and current.source_epoch is owner.source_epoch
                and current.repository is owner.repository
                and current.repository_generation == owner.repository_generation
                and current.area_generation == owner.area_generation)

    def permission_capabilities(self, owner):
        if not self.permission_owner_current(owner):
            return {}
        return self.window.tag_controller.metadata_profile_capabilities(self.window.lib)

    def permission_capture(self, owner, field, profile):
        if not self.permission_owner_current(owner):
            return None
        return self.window.tag_controller.metadata_permission_capture(self.window.lib, field, profile)

    def permission_admission_blocker(self, owner):
        if not self.permission_owner_current(owner):
            return 'The permission source or restored library changed'
        metadata = self.window.metadata_controller
        error = getattr(metadata, 'admission_error', '')
        if error:
            return 'Resolve the accepted metadata edit before revoking permission: ' + error
        if getattr(metadata, 'admission_pending', False):
            return 'Finish accepted metadata edits before revoking this permission'
        return ''

    def permission_drain_status(self, owner):
        if not self.permission_owner_current(owner):
            return PermissionDrainStatus(blocker='The permission source or restored library changed')
        window = self.window
        tags = window.tag_controller
        metadata = window.metadata_controller
        admission_blocker = self.permission_admission_blocker(owner)
        if admission_blocker:
            return PermissionDrainStatus(blocker=admission_blocker)
        if metadata._state_commit_error:
            return PermissionDrainStatus(blocker=metadata._state_commit_error)
        error = metadata.queue_error() or metadata._retirement_error()
        if error:
            return PermissionDrainStatus(blocker=error)
        permission_job = tags.busy and tags._busy_kind == 'metadata-permission'
        source_active = (tags.busy and not permission_job or tags.checking
                         or tags.owner.pending and not permission_job)
        committer = getattr(window, '_state_committer', None)
        if (source_active or getattr(window, '_state_publication', False)
                or tags.state_commit_owned or tags.source_ack_pending
                or metadata._state_commit_pending or metadata.tasks.pending
                or getattr(committer, 'pending', False)
                or getattr(window, '_refresh_worker', None) is not None):
            return PermissionDrainStatus(waiting=True)
        # Finished source results still own their readback/ACK continuations.
        if (metadata._readback_group is not None or metadata._retirement_ack is not None
                or metadata._retirement_group_ack is not None or window.settings.get(ACKS)):
            return PermissionDrainStatus(waiting=True)
        for job in window.settings.get(KEY, ()):
            if (job.get('source'), job.get('library_id')) != (owner.source, owner.library_id):
                continue
            if metadata_save_controller.is_save(job):
                save = metadata_save_controller.validate_job(job)
                captured = any(row['request'] is not None for row in save['fields'])
                unfinished = save['cursor'] < len(save['fields'])
            else:
                captured = job.get('request') is not None
                unfinished = captured
            if captured and unfinished:
                return PermissionDrainStatus(blocker=
                    'Finish or reconcile captured metadata saves before revoking this permission')
        return PermissionDrainStatus()

    @contextmanager
    def permission_lease(self, owner, authority):
        if not self.permission_owner_current(owner):
            raise WriteProofError('The selected permission no longer owns this library')
        tags = self.window.tag_controller
        store = tags.make_metadata_profile_store(self.window.lib, authority.field,
                                                profile=authority.profile)
        if store.authority != authority:
            raise WriteProofError('The selected metadata permission changed before revocation')
        with store.lease._lock():
            if store.journal.exists() or store.journal.is_symlink():
                raise RecoveryRequired('Reconcile native recovery before revoking its permission')
            # Existing admission verifies actual DBID/schema and closed apps.
            # No transaction, mutation or recovery is dispatched here.
            connection = store.lease._connect()
            connection.close()
            if not self.permission_owner_current(owner):
                raise WriteProofError('The selected permission owner changed during admission')
            yield

    def run_permission_job(self, work, finished):
        return self.window.tag_controller._run_source_job('metadata-permission', work, finished)

    def permission_invalidate(self, owner):
        window = self.window
        tags = window.tag_controller
        tags.configure(tags.lib, tags.verified)

    def permission_notify(self, message, *, attention=False):
        window = self.window
        window._flash_status(message, 12 if attention else 5)
        window._sync_rekordbox_connection()
        if not window._shutting_down:
            window.metadata_controller.schedule()

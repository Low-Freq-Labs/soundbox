"""Read-only footer projection. Only verified source ACKs reset the progress clock."""
from collections import Counter
from time import monotonic

from PySide6.QtCore import QTimer


def _label(operation):
    if operation['kind'] == 'cue':
        return 'Hot' if operation['page'] == 'hot' else 'Memory'
    return 'BPM' if operation['operation'] in ('bpm', 'double', 'halve') else 'Grid'


class SaveStatus:
    def __init__(self, tags):
        self.tags = tags
        self.rejections = {}
        self.started = None
        self.confirmed = False
        self.timer = QTimer(tags)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.refresh)

    def reject(self, domain, reason):
        self.rejections[domain] = (self.tags._tag_state_epoch(), reason)
        self.refresh()

    def accept(self, domain):
        if self.rejections.pop(domain, None):
            self.refresh()

    def refresh(self):
        window = self.tags._tag_intent_owner
        if self.tags._closing or getattr(window, '_shutting_down', False):
            self.timer.stop()
            return
        sync = getattr(window, '_sync_edit_status', None)
        if sync is not None:
            sync()

    def acknowledged(self, *_):
        self.started = monotonic()
        self.confirmed = True

    def _reset_progress(self):
        self.timer.stop()
        self.started = None
        self.confirmed = False

    def text(self):
        tags = self.tags
        prep = getattr(tags._tag_intent_owner, 'prep_controller', None)
        lane = tags.tag_state_lane
        try:
            pending = tags.pending
            if tags.queue_error(presentation=True):
                self._reset_progress()
                return 'Saved My Tag assignment needs attention — check the original library before retrying'
            jobs = prep.pending if prep is not None else ()
            invalid = prep.validation_error(jobs) if prep is not None else ''
            if invalid:
                self._reset_progress()
                return 'Saved prep edits need attention — ' + invalid
            counts = Counter(_label(op) for job in jobs for op in job['operations'])
            if pending:
                counts['My Tags'] = tags.assignment_count
            local = len(lane.queue) + len(lane.failed)
            tag_count = counts['My Tags'] + len(lane.queue)
            warning = f'My Tags near limit ({tag_count}/256)' if tag_count >= 230 else ''
            if prep is not None:
                sizes, staged = prep.state_lane.occupancy()
                local += staged
                warning = warning or prep.state_lane.capacity_warning(sizes)
            error = lane.error or (prep.admission_error if prep is not None else '')
            reconcile = tags._tag_ack_conflict or (prep is not None and prep.needs_reconciliation())
            reason = tags.prep_update_status
            if error:
                reason = 'Unsaved locally — check storage and retry: ' + error
            elif reconcile:
                reason = 'Reconciliation required — reopen the original library before retrying'
            elif 'attention' not in reason.lower() and 'reconcil' not in reason.lower():
                reason = ''
            for job in jobs:
                failure = prep.errors.get(job['track_id']) or job['error']
                if failure and not error and not reconcile:
                    track = tags.lib.tracks_by_id.get(job['track_id']) if tags.lib else None
                    title = track.name if track and track.source_uuid == job.get('source_uuid') else 'Original track'
                    reason = f'Prep needs attention — {title}: {failure} · check source before retry'
                    if prep.endpoint_retry_owner(job) is not None:
                        reason += ' · right-click here or focus and press Shift+F10 to retry tempo save'
                    break
            if pending and pending[0]['error'] and not reason:
                targets = pending[0]['request']['tracks']
                first = targets[0]
                track = tags.lib.tracks_by_id.get(first['track_id']) if tags.lib else None
                # Assignment targets carry native IDs. A logical key may refer
                # to another track, and resolving aliases must not scan the library.
                name = f"rekordbox track {first['track_id']}"
                if (track and track.native_id == first['track_id']
                        and track.source_uuid == first['source_uuid']
                        and tags._tag_source_current(pending[0])):
                    name = track.name or name
                reason = f"My Tags need attention — {name} ({len(targets)}): {pending[0]['error']} · check source before retry"

        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            self._reset_progress()
            return 'Saved edits need attention — check the original library before retrying'
        refused = [message for epoch, message in self.rejections.values()
                   if epoch == tags._tag_state_epoch()]
        if not counts and not local:
            self._reset_progress()
            if not error:
                reason = ''
            if refused:
                previous = [message.replace('queue full', 'queue was full') for message in refused]
                reason = ' · '.join(filter(None, [reason, *previous, 'Change rejected — repeat the edit']))
            return reason
        now = monotonic()
        if self.started is None:
            self.started = now
        if not self.timer.isActive() and not tags._closing and hasattr(tags._tag_intent_owner, '_sync_edit_status'):
            self.timer.start()
        age = max(0, int(now - self.started))
        if not reason:
            if tags._tag_waiting or (prep is not None and prep._native_owner_not_before > now):
                reason = 'Waiting — quit rekordbox and its agent to save'
            elif tags.busy:
                reason = 'Writing My Tags' if tags._busy_kind == 'tags' else 'Saving to library'
            elif tags.tag_ack_pending or (prep is not None and prep.busy):
                reason = 'Confirming save'
            elif age >= 60:
                reason = 'No progress — check storage and close rekordbox before retrying'
            else:
                reason = 'Waiting to save'
            if age >= 60 and not reason.startswith('No progress'):
                reason += ' · No confirmed progress yet'
        parts = [reason]
        if refused:
            parts.extend(refused)
            parts.append('Change rejected — repeat the edit when space is available')
        elif warning:
            parts.append(warning)
        if counts:
            parts.append('Local queue: ' + ', '.join(f'{name} {n}' for name, n in counts.items()))
        if local:
            parts.append(f'{local} not yet saved locally')
        parts.append(f'Last library save {age}s ago' if self.confirmed else f'{age}s since first observed')
        return ' · '.join(parts)

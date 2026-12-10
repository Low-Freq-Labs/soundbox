"""Bound metadata gestures before worker-owned canonical/source publication.

Pending feedback is separate from authoritative settings. A gesture becomes the
existing frozen Save/legacy protocol only on a free lane; that exact plan survives
admission failure/retry. Ordinary edits never wait for disk or source workers.
"""
from copy import deepcopy
from dataclasses import dataclass
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer

from soundbox import metadata_catalog, metadata_fields, metadata_save
from soundbox.rekordbox_write import WriteProofError


@dataclass(frozen=True)
class MetadataGesture:
    identity: str
    owner: tuple
    source: tuple
    binding: tuple
    changes: dict
    catalogs: dict | None
    observations: dict | None
    profiles: dict | None
    text: dict
    causal_operations: tuple[str, ...]
    display: dict
    native_values: dict
    cost: int
    local: bool = False
    permission_epoch: object = None


class MetadataIntentAdmission(QObject):
    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.window = controller.window
        self.staged = []
        self.active = False
        self.error = ''
        self.stopping = False
        self.capturing = False
        self.plan = None
        self._captured = None
        self._own_results = {}
        self._gesture_operations = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.pump)
        controller.tags.idle.connect(self.schedule)
        controller.tags.changed.connect(self.schedule)

    @property
    def enabled(self):
        return (getattr(self.window, '_state_repository', None) is not None
                and (callable(getattr(self.window, '_commit_tag_state', None))
                     or getattr(self.window, '_state_committer', None) is not None))

    @property
    def pending(self):
        return bool(self.staged) or self.active

    def _owner(self):
        repository = getattr(self.window, '_state_repository', None)
        return (repository, getattr(repository, 'generation', None),
                getattr(getattr(repository, 'area', None), 'generation', None))

    def _source(self):
        library = self.window.lib
        return ((str(library.source), library.source_kind, library.source_library_id)
                if library is not None else None)

    @staticmethod
    def _binding(track):
        return (track.track_id, track.native_id if track.source_uuid else '', track.source_uuid,
                track.source_native_path or str(track.path))

    def _operations(self, binding):
        from .metadata_save_controller import is_save
        result = []
        for job in self.controller.pending:
            if (job.get('local_id'), job.get('native_id'), job.get('track_uuid'), job.get('path')) != binding:
                continue
            if is_save(job):
                save = job.get('request')
                if isinstance(save, dict):
                    result.extend(row['operation_id'] for row in save.get('fields', [])[save.get('cursor', 0):])
            elif isinstance(job.get('id'), str):
                result.append(job['id'])
        # ACK completion can emit a reentrant gesture before publishing its
        # resulting Library. Retain only that exact old GUI owner in this case.
        result.extend(operation for operation, row in self._own_results.items()
                      if row['before_library'] is self.window.lib and row['binding'] == binding)
        result.extend('gesture:' + row.identity for row in self.staged if row.binding == binding)
        return tuple(dict.fromkeys(result))

    def _expanded_operations(self, operations):
        result = set(operations)
        for operation in operations:
            if operation.startswith('gesture:'):
                result.update(self._gesture_operations.get(operation[8:], ()))
        return result

    @staticmethod
    def _queue_operations(queue):
        from .metadata_save_controller import is_save
        return {operation for job in queue for operation in (
            (row['operation_id'] for row in job['request']['fields'][job['request']['cursor']:])
            if is_save(job) else (job['id'],))}

    def enqueue(self, track_id, changes, *, catalogs=None, observations=None):
        c = self.controller
        w = self.window
        try:
            if self.stopping or c.closing or w._shutting_down or w._state_maintenance:
                raise ValueError('Library operation in progress')
            if c.permission_change_pending:
                raise ValueError('Finishing a metadata permission change')
            if self.error:
                raise ValueError(self.error)
            removal=getattr(w,'removal_controller',None)
            if track_id in getattr(removal,'pending_delete_ids',()):
                raise ValueError('This track is being deleted')
            if type(changes) is not dict or not changes:
                raise ValueError('A complete metadata Save is required')
            library = w.lib
            if not library or library.source_kind != 'rekordbox-db' or not c.tags.verified:
                raise ValueError('Refresh the native library before editing metadata')
            track = library.tracks_by_id.get(track_id)
            if track is None or track_id in library.source_binding_issues:
                raise ValueError('Refresh the native song identity before editing metadata')
            binding = self._binding(track)
            source = self._source()
            if self.staged and (self.staged[0].owner != self._owner() or self.staged[0].source != source):
                raise ValueError('Return to the original library to finish pending metadata edits')
            whole = bool(set(changes) - {'title', 'artist'} or
                         c._field_text_enabled and c.whole_saves.admits_text(changes))
            reason = c.reason(check_permission=not whole, admitting=True)
            if reason:
                raise ValueError(reason)
            if whole and (not track.source_uuid or track.imported):
                raise ValueError('Refresh the native song identity before editing metadata')
            cost = 1 if whole else 2
            if len(c.pending) + sum(row.cost for row in self.staged) + cost > 256:
                raise ValueError('Wait for pending metadata saves to finish')
            from .metadata_controller import _intent_value
            for name in ('title', 'artist'):
                if name in changes:
                    _intent_value(changes[name], 'artist')
            profiles = None
            opening = None
            selected_catalogs = None
            display = dict(changes)
            native_values = {}
            if whole:
                from .metadata_save_controller import raw_track, related_names
                contracts = {field.editor: field for field in metadata_fields.FIELDS}
                if set(changes) - set(contracts):
                    raise ValueError('Saving this field is unavailable')
                names = [contracts[editor].name for editor in changes]
                profiles = c.whole_saves._profiles(library, track, names)
                if (c.whole_saves.factory is None and c.whole_saves.profile_factory is None
                        or c.whole_saves.available is not None and not c.whole_saves.available(library, profiles)):
                    raise WriteProofError('Saving these fields is unavailable for this library')
                current = raw_track(track)
                opening = deepcopy(current if observations is None else observations)
                operations = self._operations(binding)
                projected_opening = self._project_observations(opening, current, binding, operations)
                for name in names:
                    if not metadata_fields.same_raw(metadata_fields.raw_value(name, projected_opening),
                                                    metadata_fields.raw_value(name, current)):
                        raise ValueError('The song information changed; reopen Track information before saving')
                nontext = {editor: value for editor, value in changes.items() if editor not in ('title', 'artist')}
                causal_values = {}
                from .metadata_save_controller import is_save
                for job in c.pending:
                    if is_save(job) and (job['local_id'], job['native_id'], job['track_uuid'], job['path']) == binding:
                        causal_values.update({row['field']: row['value']
                                              for row in job['request']['fields'][job['request']['cursor']:]})
                for gesture in self.staged:
                    if gesture.binding == binding:
                        causal_values.update(gesture.native_values)
                prepared = (metadata_fields.prepare_save_values(nontext, projected_opening,
                    profiles=profiles, related_names=related_names(track), causal_values=causal_values)
                    if nontext else {})
                native_values = {name: row['value'] for name, row in prepared.items()}
                if ('hot_cue_auto_load' in prepared and 'hot_cue_auto_load' in causal_values
                        and profiles['hot_cue_auto_load'] == metadata_fields.HOT_CUE_AUTO_LOAD_FIELD_PROFILE):
                    # A displayed initial On cannot hide the intervening Off.
                    # Use the same measured predecessor law as frozen Saves.
                    metadata_fields.prepare_save_values(
                        {'hotCueAutoLoad': changes['hotCueAutoLoad']},
                        {'HotCueAutoLoad': causal_values['hot_cue_auto_load']},
                        profiles={'hot_cue_auto_load': profiles['hot_cue_auto_load']})
                source_catalogs = library.source_metadata_catalogs if catalogs is None else catalogs
                selected_catalogs = {}
                for name, row in prepared.items():
                    if name in metadata_catalog.TABLES:
                        selected_catalogs[name] = metadata_catalog.selected(
                            source_catalogs, name, row['raw_expected'], row['value'])
                        if name == 'key':
                            chosen = next((item for item in selected_catalogs[name] if item['ID'] == row['value']), None)
                            display[contracts[name].editor] = metadata_catalog.label(name, chosen) if chosen else ''
                # Keep opening cells exact; subsequent own ACK projection is
                # limited to the operation IDs captured with this gesture.
            else:
                if set(changes) - {'title', 'artist'}:
                    raise ValueError('Those metadata fields need their separate native save profile')
                operations = self._operations(binding)
            gesture = MetadataGesture(uuid4().hex, self._owner(), source, binding,
                deepcopy(changes), selected_catalogs, opening, deepcopy(profiles),
                dict(title=track.name, artist=track.artist), operations, deepcopy(display), native_values, cost,
                permission_epoch=getattr(c.tags, 'metadata_permission_epoch', None))
        except (ValueError, KeyError, TypeError, AttributeError, WriteProofError) as error:
            w._flash_status(str(error), 12)
            return False
        self.staged.append(gesture)
        self._record_key_gesture(gesture)
        self._notify((track_id,))
        c.status('Metadata edits pending — saving locally')
        self.schedule()
        return True

    def display_fields(self, track):
        if self.capturing or not self.staged or self._source() != self.staged[0].source:
            return {}
        binding = self._binding(track)
        result = {}
        for gesture in self.staged:
            if gesture.binding == binding and gesture.owner == self._owner():
                result.update(gesture.display)
        return result

    def editor_values(self, track):
        """Keep selected catalog IDs separate from their pending captions."""
        if not self.display_fields(track):
            return {}
        binding = self._binding(track)
        result = {}
        for gesture in self.staged:
            if gesture.binding == binding and gesture.owner == self._owner():
                result.update({name: value for name, value in gesture.changes.items()
                               if name in metadata_catalog.TABLES})
        return result

    def enqueue_local(self, track_id, changes, *, allow_revert=False):
        """Stage existing portable-library edits without a native queue/job."""
        from soundbox.paths import TITLE_MAX, ARTIST_MAX
        from soundbox.track_info import validate
        c = self.controller
        w = self.window
        try:
            if (not self.enabled or self.stopping or c.closing or w._shutting_down
                    or w._state_maintenance or not w.lib or w.lib.source_kind == 'rekordbox-db'):
                raise ValueError('Library operation in progress')
            if self.error:
                raise ValueError(self.error)
            removal=getattr(w,'removal_controller',None)
            if track_id in getattr(removal,'pending_delete_ids',()):
                raise ValueError('This track is being deleted')
            if type(changes) is not dict or not changes:
                raise ValueError('Track information changes are required')
            track = w.lib.tracks_by_id.get(track_id)
            if track is None:
                raise ValueError('The song changed; reopen this editor')
            if self.staged and (self.staged[0].owner != self._owner() or self.staged[0].source != self._source()):
                raise ValueError('Return to the original library to finish pending metadata edits')
            if len(self.staged) >= 256:
                raise ValueError('Wait for pending metadata saves to finish')
            validated = validate({key: value for key, value in changes.items() if key not in ('title', 'artist')})
            for key, limit in (('title', TITLE_MAX), ('artist', ARTIST_MAX)):
                if key not in changes:
                    continue
                value = changes[key]
                if type(value) is not str or '\0' in value or len(value) > limit or (not allow_revert and not value.strip()):
                    raise ValueError(f'{key.title()} must contain 1–{limit} characters')
                validated[key] = value.strip() if allow_revert else value
            display = dict(validated)
            if allow_revert and any(key in validated and not validated[key] for key in ('title', 'artist')):
                from soundbox import engine
                titles = dict(w.titles)
                artists = dict(w.overrides)
                for key, store in (('title', titles), ('artist', artists)):
                    if key in validated and not validated[key]:
                        store.pop(track_id, None)
                row = engine.track_row(track, artists, titles, registry=w.lib.artist_registry,
                    junk=w._title_junk(), library=w.lib)
                for key in ('title', 'artist'):
                    if key in validated and not validated[key]:
                        display[key] = row[key]
            gesture = MetadataGesture(uuid4().hex, self._owner(), self._source(), self._binding(track),
                validated, None, None, None, {}, (), display, {}, 1, local=True)
        except (ValueError, TypeError, AttributeError) as error:
            w._flash_status(str(error), 12)
            return False
        self.staged.append(gesture)
        self._record_key_gesture(gesture)
        self._notify((track_id,))
        c.status('Metadata edits pending — saving locally')
        self.schedule()
        return True

    def _record_key_gesture(self, gesture):
        if 'key' not in gesture.changes:
            return
        epochs = getattr(self.controller, '_analysis_key_epochs', None)
        if epochs is None:
            epochs = self.controller._analysis_key_epochs = {}
        track_id = gesture.binding[0]
        epochs[track_id] = epochs.get(track_id, 0) + 1

    def _local_plan(self, gesture):
        replacements = {}
        removals = []
        for key, value in gesture.changes.items():
            if key in ('title', 'artist'):
                path = ('title_overrides' if key == 'title' else 'artist_overrides', gesture.binding[0])
                if value:
                    replacements[path] = value
                else:
                    removals.append(path)
            else:
                replacements[('settings', 'track_info', gesture.binding[0], key)] = value
        from .metadata_controller import KEY
        queue = deepcopy(self.window.settings.get(KEY, []))
        return dict(replacements=replacements, removals=tuple(removals), before_queue=queue, after_queue=queue)

    def _notify(self, track_ids):
        w = self.window
        w._invalidate_rows(track_ids)
        changed = getattr(w, '_metadata_admission_changed', None)
        if callable(changed):
            changed(tuple(track_ids))

    def schedule(self):
        if self.pending and not self.active and not self.error and not self.stopping:
            self.timer.start(0)

    def _current(self, gesture):
        track = self.window.lib.tracks_by_id.get(gesture.binding[0]) if self.window.lib else None
        if (self._owner() != gesture.owner or self._source() != gesture.source
                or track is None or self.window._state_maintenance
                or not gesture.local and (not self.controller.tags.verified
                    or getattr(self.controller.tags, 'metadata_permission_epoch', None) is not gesture.permission_epoch)):
            return False
        if self._binding(track) == gesture.binding:
            return True
        # Historical local-import intentions keep their logical ID only through
        # the existing verified registration projection, never an alias guess.
        if (gesture.profiles is None and gesture.binding[1:3] == ('', '')
                and str(track.path) == gesture.binding[3]):
            key = (gesture.source[0], gesture.source[2], gesture.binding[0], gesture.binding[3])
            return key in self.controller._registered_import_keys()
        return False

    def _lane_free(self):
        c = self.controller
        w = self.window
        tags = c.tags
        return not (getattr(w, '_state_publication', False) or c._state_commit_pending
                    or tags.busy or getattr(tags, 'checking', False)
                    or getattr(tags, 'state_commit_owned', False))

    def capture_plan(self, before):
        roots = dict(settings=self.window.settings, titles=self.window.titles, overrides=self.window.overrides)
        replacements = {}
        removals = []
        names = {'settings': 'settings', 'titles': 'title_overrides', 'overrides': 'artist_overrides'}

        def differences(previous, current, path):
            if previous is current:
                return
            if isinstance(previous, dict) and isinstance(current, dict):
                for key in previous.keys() | current.keys():
                    if key not in current:
                        removals.append((*path, key))
                    elif key not in previous:
                        replacements[(*path, key)] = deepcopy(current[key])
                    else:
                        differences(previous[key], current[key], (*path, key))
            elif previous != current or type(previous) is not type(current):
                replacements[path] = deepcopy(current)

        for name, root in names.items():
            differences(before[name], roots[name], (root,))
        from .metadata_controller import KEY
        self._captured = dict(replacements=replacements, removals=tuple(removals),
            before_queue=deepcopy(before['settings'].get(KEY, [])),
            after_queue=deepcopy(roots['settings'].get(KEY, [])))

    def pump(self, *, allow_shutdown=False):
        c = self.controller
        w = self.window
        if not self.staged or self.active or self.error or self.stopping:
            return False
        if w._shutting_down and not allow_shutdown:
            return False
        gesture = self.staged[0]
        if not self._current(gesture):
            self._failed(ValueError('The original metadata source or Restore owner changed; pending edits are retained'))
            return False
        if not self._lane_free():
            self.timer.start(25)
            return False
        if self.plan is None and gesture.local:
            self.plan = self._local_plan(gesture)
        if self.plan is None:
            registry_pending = getattr(w, '_metadata_registry_pending', None)
            if callable(registry_pending) and registry_pending():
                registry_error = getattr(w, '_metadata_registry_error', '')
                if registry_error:
                    self._failed(ValueError(str(registry_error)))
                    return False
                self.timer.start(25)
                return False
            before = {name: getattr(w, name) for name in ('settings', 'titles', 'overrides')}
            try:
                observations = gesture.observations
                if observations is None:
                    self._check_legacy_text(gesture)
                if observations is not None:
                    from .metadata_save_controller import raw_track
                    track = w.lib.tracks_by_id[gesture.binding[0]]
                    observations = self._project_observations(
                        observations, raw_track(track), gesture.binding, gesture.causal_operations)
                    selected = c.whole_saves._profiles(w.lib, track,
                        [{field.editor: field.name for field in metadata_fields.FIELDS}[name]
                         for name in gesture.changes])
                    if selected != gesture.profiles:
                        raise WriteProofError('The captured metadata permission profiles changed')
                self.capturing = True
                self._captured = None
                accepted = c.enqueue(gesture.binding[0], deepcopy(gesture.changes),
                    catalogs=self._project_catalogs(gesture), observations=deepcopy(observations))
                if not accepted or self._captured is None:
                    raise ValueError('The pending metadata gesture could not be prepared; its input is retained')
                self.plan = self._captured
                old = self._queue_operations(self.plan['before_queue'])
                self._gesture_operations[gesture.identity] = tuple(
                    self._queue_operations(self.plan['after_queue']) - old)
            except Exception as error:
                self._failed(error)
                return False
            finally:
                self.capturing = False
                for name, value in before.items():
                    setattr(w, name, value)
        plan = self.plan
        from .metadata_controller import KEY
        self.active = True

        def current():
            return bool(self.staged and self.staged[0] is gesture and self._current(gesture))

        def committed():
            self.active = False
            self.staged.pop(0)
            self.plan = None
            self.error = ''
            if gesture.local and w.lib is not None:
                w.lib.info_overrides = w.settings.get('track_info', {})
            self._notify((gesture.binding[0],))
            admitted = getattr(w, '_metadata_admitted', None)
            if callable(admitted):
                admitted(gesture.binding[0], gesture.changes)
            if not self.staged:
                self._own_results.clear()
                self._gesture_operations.clear()
            c.status('Metadata saves pending' if c.pending or self.staged else '')
            self.schedule()
            c.schedule()

        def failed(error):
            self.active = False
            self._failed(error)

        allowed = [plan['before_queue']]
        if plan['after_queue'] != allowed[0]:
            allowed.append(plan['after_queue'])
        try:
            endpoint = getattr(w, '_commit_tag_state', None)
            if callable(endpoint):
                accepted = endpoint(plan['replacements'], plan['removals'], committed, failed,
                    current=current, expected_queues={KEY: allowed})
            else:
                accepted = w._state_committer.submit(plan['replacements'], plan['removals'], committed, failed,
                    current=current, expected_queues={KEY: allowed})
        except (OSError, ValueError, RuntimeError) as error:
            failed(error)
            return False
        if not accepted:
            self.active = False
            self.timer.start(25)
        return bool(accepted)

    def _failed(self, error):
        self.error = 'Metadata edit not yet saved — ' + (str(error) or 'local storage needs attention')
        self.timer.stop()
        self.controller.status(self.error, attention=True)
        if self.staged:
            self._notify(tuple(dict.fromkeys(row.binding[0] for row in self.staged)))

    def retry(self):
        if not self.staged or self.active or self.stopping or not self._current(self.staged[0]):
            return False
        registry_retry = getattr(self.window, '_retry_metadata_registry', None)
        if callable(registry_retry):
            registry_retry()
        self.error = ''
        self.controller.status('Metadata edits pending — saving locally')
        self.schedule()
        return True

    def flush(self):
        self.timer.stop()
        if self.error:
            return False
        while self.pending:
            coordinator = getattr(self.window, '_state_committer', None)
            if coordinator is not None and coordinator.owner.pending:
                coordinator.owner.drain()
                if self.error:
                    return False
                if not self.pending:
                    break
            if not self.active and not self.pump(allow_shutdown=True):
                return False
            coordinator = getattr(self.window, '_state_committer', None)
            if coordinator is None:
                return False
            coordinator.owner.drain()
            if self.error:
                return False
        return True

    def failure_retention_capture(self):
        # RAM acceptance is not a durable recovery record. A failed flush must
        # keep Quit/Restore open rather than dropping these accepted gestures.
        return None if self.pending or self.error else ()

    def stop(self):
        self.stopping = True
        self.timer.stop()

    def _project_observations(self, opening, current, binding, operations):
        projected = deepcopy(opening)
        operations = self._expanded_operations(operations)
        for operation, result in self._own_results.items():
            if (operation not in operations or result['binding'] != binding
                    or result['source'] != self._source() or result['owner'] != self._owner()):
                continue
            for column, before, after in result['effects']:
                if (column in projected and column in current
                        and metadata_fields.same_raw(projected[column], before)):
                    projected[column] = deepcopy(after)
        return projected

    def _project_catalogs(self, gesture):
        catalogs = deepcopy(gesture.catalogs)
        if catalogs is None:
            return None
        operations = self._expanded_operations(gesture.causal_operations)
        for operation, result in self._own_results.items():
            if (operation not in operations or result['binding'] != gesture.binding
                    or result['source'] != gesture.source or result['owner'] != gesture.owner):
                continue
            for field, rows in result.get('catalogs', {}).items():
                if field not in catalogs:
                    continue
                combined = {row['ID']: row for row in catalogs[field]}
                for row in rows:
                    if row['ID'] in combined and not metadata_catalog.same_rows([combined[row['ID']]], [row]):
                        raise WriteProofError('The captured native catalog meaning changed')
                    combined[row['ID']] = deepcopy(row)
                catalogs[field] = list(combined.values())
        return catalogs

    def _check_legacy_text(self, gesture):
        track = self.window.lib.tracks_by_id[gesture.binding[0]]
        if gesture.binding[1:3] == ('', '') and self._binding(track) != gesture.binding:
            return  # _current() already required its exact accepted registration.
        operations = self._expanded_operations(gesture.causal_operations)
        for field, opening in gesture.text.items():
            projected = opening
            for operation, result in self._own_results.items():
                if (operation not in operations or result['binding'] != gesture.binding
                        or result['source'] != gesture.source or result['owner'] != gesture.owner):
                    continue
                for name, before, after in result.get('text_effects', ()):
                    if name == field and metadata_fields.same_raw(projected, before):
                        projected = after
            current = track.name if field == 'title' else track.artist
            if not metadata_fields.same_raw(projected, current):
                raise ValueError('The song information changed before this metadata gesture could be saved')

    def note_ack(self, save, library, written=None):
        metadata_save.validate(save)
        binding = save['binding']
        owner = (binding['local_id'], binding['native_id'], binding['track_uuid'], binding['path'])
        for row, result in zip(save['fields'], save['results']):
            request = row['request'] or {}
            column = metadata_fields.field_contract(row['field']).column
            before = request.get('raw_expected', row['raw_expected'])
            effects = [(column, before, result['raw_value'])]
            related_uuid = metadata_save.result_related_uuid(row, result['raw_value'])
            if related_uuid is not None:
                uuid_column = metadata_fields.related_uuid_column(row['field'])
                track = self.window.lib.tracks_by_id.get(binding['local_id'])
                if track is not None and uuid_column in track.source_metadata_raw:
                    effects.append((uuid_column, track.source_metadata_raw[uuid_column], related_uuid))
            if (row['field'] == 'artist' and 'album_expected' in request
                    and request['album_expected'] is None and written is not None
                    and metadata_fields.same_raw(written.get('AlbumID'), '')):
                effects.append(('AlbumID', None, ''))
            self._own_results[row['operation_id']] = dict(binding=owner, source=self._source(),
                owner=self._owner(), effects=tuple(effects),
                text_effects=((row['field'], row['expected'], row['value']),)
                    if row['field'] in ('title', 'artist') else (),
                catalogs={row['field']: deepcopy(row['catalog'])}
                    if row['field'] in metadata_catalog.TABLES else {},
                before_library=self.window.lib)
        if not self.pending:
            QTimer.singleShot(0, self, self._clear_unused_results)

    def _clear_unused_results(self):
        if not self.pending:
            self._own_results.clear()

    def note_legacy_ack(self, job, library):
        request = job.get('request') or {}
        before = request.get('expected')
        if before is None:
            return
        field = job['field']
        column = 'Title' if field == 'title' else 'Artist'
        self._own_results[job['id']] = dict(
            binding=(job['local_id'], job['native_id'], job['track_uuid'], job['path']),
            source=self._source(), owner=self._owner(), effects=((column, before, job['value']),),
            text_effects=((field, before, job['value']),), before_library=self.window.lib)
        if not self.pending:
            QTimer.singleShot(0, self, self._clear_unused_results)

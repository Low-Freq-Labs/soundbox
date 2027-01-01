"""Versioned whole-Save owners on metadata's existing FIFO and source lane.

Admission requires independently accepted per-field permissions or an explicit
test factory. Historical Title/Artist rows keep their own controller path.
"""
from copy import deepcopy
import time

from PySide6.QtCore import QTimer

from soundbox import metadata_catalog, metadata_fields as fields, metadata_save as saves, shared_imports, source_truth
from soundbox import rekordbox_metadata_field_store as native
from soundbox import rekordbox_hot_cue_profile as analysed_switch
from soundbox import rekordbox_ordinary_scalar as ordinary
from soundbox import rekordbox_ordinary_related as ordinary_related
from soundbox import rekordbox_ordinary_text as ordinary_text
from soundbox.rekordbox_write import RecoveryRequired, WriteProofError, assert_rekordbox_closed, _digest
from soundbox.native_ack import NativeAck
from soundbox.state_repository import StateChangedError, VerificationChanged

FORMAT = 'soundbox-native-metadata-save-job-v1'
TOKENS = 'metadata_field_tokens'


def is_save(job):
    return isinstance(job, dict) and job.get('format') == FORMAT


def same_job(left, right):
    if is_save(left) or is_save(right):
        try:return _digest(left) == _digest(right)
        except (ValueError, TypeError):return False
    return left == right


def validate_job(job):
    expected = {'format', 'id', 'source', 'library_id', 'local_id', 'native_id', 'track_uuid', 'path',
                'field', 'value', 'request', 'retry', 'error'}
    if type(job) is not dict or not expected <= set(job) <= expected | {'analysis_audio'} or job['field'] != 'save' or job['value'] != '':
        raise ValueError('Unknown complete metadata Save wrapper')
    if 'analysis_audio' in job:
        from soundbox.reanalysis import validate_audio
        validate_audio(job['analysis_audio'])
    save = saves.validate(job['request'])
    if 'analysis_audio' in job and [row['field'] for row in save['fields']] != ['key']:
        raise ValueError('Detected Key audio ownership requires a Key-only Save')
    binding = save['binding']; scope = save['scope']
    if (save['error'] or job['id'] != save['id'] or job['source'] != scope['source']
            or job['library_id'] != scope['library_id'] or any(job[key] != binding[key]
                for key in ('local_id', 'native_id', 'track_uuid', 'path'))):
        raise ValueError('Metadata Save wrapper differs from its complete source/song owner')
    for row in save['fields']:
        native.validate_profile(row['field'], row['profile'])
        if row['request'] is not None and 'raw_expected' not in row['request']:
            raise ValueError('Complete metadata Saves cannot dispatch historical text requests')
    return save


def intents(job):
    if is_save(job):
        save = job['request']
        return tuple((row['field'], row['value']) for row in save['fields'][save['cursor']:])
    return ((job['field'], job['value']),)


def scalar_jobs(pending):
    """Read-only legacy text view; dispatch and queue ownership stay versioned."""
    for job in pending:
        if not is_save(job):
            yield job
            continue
        save=job['request']
        for row in save['fields'][save['cursor']:]:
            if row['field'] not in ('title','artist'):continue
            scalar={key:value for key,value in job.items() if key!='format'}
            scalar.update(id=row['operation_id'],field=row['field'],value=row['value'],request=row['request'])
            if row['curation'] is not None:scalar['curation']=row['curation']
            yield scalar


def display_fields(job):
    if not is_save(job):return {}
    save = job['request']; result = {}
    for row in save['fields'][save['cursor']:]:
        contract = fields.field_contract(row['field'])
        value = fields.display_value(row['field'], row['value'])
        if row['field'] == 'key':
            if row['value'] == '0':
                result[contract.editor] = ''
                continue
            selected = [item for item in row['catalog'] if item['ID'] == row['value']]
            if len(selected) != 1:raise WriteProofError('Selected native Key display is unavailable')
            value = metadata_catalog.label('key', selected[0])
        result[contract.editor] = value
    return result


def presentation_queue(controller, track):
    """Validate only this song's Save projection; never authorize source work.

    Browser rows cannot each revalidate every unrelated whole-Save envelope.
    Legacy framing still follows its existing check. Admission, pumping and
    ACK publication retain the complete FIFO validator independently.
    """
    pending = controller.pending
    if not any(is_save(job) for job in pending):return None
    if (getattr(controller, '_state_commit_error', '')
            or getattr(controller, '_retirement_error', lambda: '')()
            or controller._migration_error()):
        raise ValueError('Metadata presentation needs attention')
    from .metadata_controller import _validate_queue
    _validate_queue([job for job in pending if not is_save(job)])
    window = controller.window
    if window.lib is None:return []
    context = (str(window.lib.source), window.lib.source_library_id, track.track_id,
               track.native_id, track.source_uuid, track.source_native_path or str(track.path))
    selected = []
    for job in pending:
        if (job.get('source'), job.get('library_id'), job.get('local_id'), job.get('native_id'),
                job.get('track_uuid'), job.get('path')) != context:continue
        if is_save(job):
            validate_job(job)
            if type(job['retry']) is not bool or type(job['error']) is not str:
                raise ValueError('Invalid metadata Save presentation framing')
        selected.append(job)
    return selected


def raw_track(track):
    columns = ({field.column for field in fields.FIELDS} | {fields.related_uuid_column(field.name)
               for field in fields.FIELDS if field.encoding=='related'} | set(ordinary.ELIGIBILITY_COLUMNS))
    raw = {column:track.source_metadata_raw[column] for column in columns if column in track.source_metadata_raw}
    return {**raw, 'ID': track.native_id, 'UUID': track.source_uuid,
            'FolderPath': track.source_native_path or str(track.path)}


def related_names(track):
    return dict(artist=track.artist, album=track.info.get('album', ''), genre=track.genre,
                label=track.info.get('label', ''))


def confirmed_assertions(save):
    """Bind completed fields and remaining no-ops to the next SQL transaction."""
    assertions=[]
    for row,result in zip(save['fields'],save['results']):
        catalog = (metadata_catalog.selected({row['field']:row['catalog']},row['field'],result['raw_value'],row['value'])
                   if row['catalog'] is not None else None)
        assertions.append(dict(field=row['field'],raw_expected=result['raw_value'],expected=row['value'],value=row['value'],catalog=catalog))
        if row['profile'] in (analysed_switch.PROFILE, ordinary.PROFILE, ordinary_related.PROFILE, ordinary_text.PROFILE):
            assertions[-1]['profile'] = row['profile']
        related_uuid = saves.result_related_uuid(row,result['raw_value'])
        if related_uuid is not None:assertions[-1]['related_uuid']=related_uuid
    for row in save['fields'][save['cursor']:]:
        if row['noop']:
            assertion = {key: deepcopy(row[key]) for key in ('field', 'raw_expected', 'expected', 'value', 'catalog')}
            assertion['raw_expected'] = saves.assertion_raw(save, row)
            if row['profile'] in (analysed_switch.PROFILE, ordinary.PROFILE, ordinary_related.PROFILE, ordinary_text.PROFILE):
                assertion['profile'] = row['profile']
            assertions.append(assertion)
    return tuple(assertions)


class _Publication:
    """Reuse the controller's joined canonical-publication source reservation."""
    def __init__(self, job, epoch, scope):
        self.job = deepcopy(job); self.epoch = epoch; self.scope = scope
        self.token = object(); self.reserved = False; self.staging = False; self.stage_before = None

    def current(self, pending, epoch, scope):
        return self.epoch == epoch and self.scope == scope and bool(pending) and same_job(pending[0], self.job)


class MetadataSaveController:
    def __init__(self, controller, factory, *, available=None, profile_factory=None,
                 profile_capabilities=None, profile_selector=None, permission_preparer=None):
        self.controller = controller; self.factory = factory; self.available=available
        self.profile_factory = profile_factory
        self.profile_capabilities = profile_capabilities
        self.profile_selector = profile_selector
        self.permission_preparer = permission_preparer

    def admits_text(self, changes):
        return (self.factory is not None or self.profile_factory is not None) and (self.available is None or self.available(self.controller.window.lib,tuple(changes)))

    def _legacy_store(self, lib, field, profile):
        """Adapt only the established default profile to the old factory API."""
        if self.factory is None or profile != native.profile_for(field):
            raise WriteProofError('This profile needs its explicit metadata factory')
        return self.factory(lib, field)

    def _profiles(self, lib, track, names):
        capabilities = (self.profile_capabilities(lib) if self.profile_capabilities is not None else
                        {(name, native.profile_for(name)): None for name in names})
        if self.profile_selector is not None:
            if self.profile_factory is None:
                raise WriteProofError('Explicit generated profile selection needs its own factory')
            selected = self.profile_selector(lib, track, tuple(names), capabilities)
            if type(selected) is not dict or set(selected) != set(names):
                raise WriteProofError('Explicit metadata selection lost its complete field catalog')
            for name, profile in selected.items():
                native.validate_profile(name, profile)
                if (name, profile) not in capabilities:
                    raise WriteProofError('Explicit metadata selection exceeds its declared capabilities')
        else:
            selected = native.select_profiles(names, capabilities)
        if analysed_switch.PROFILE in selected.values():
            # Only complete copied-reader observations can prepare this profile;
            # old caches and missing cells remain unavailable until refresh.
            analysed_switch.validate_eligibility(track.source_metadata_raw)
        return selected

    def _store(self, lib, field, save):
        """A factory cannot redirect an intent to an identically keyed copy."""
        matches = [row for row in save['fields'] if row['field'] == field]
        if len(matches) != 1:
            raise WriteProofError('Metadata store needs its exact Save field owner')
        profile = matches[0]['profile']
        store = (self.profile_factory(lib, field, profile=profile) if self.profile_factory is not None
                 else self._legacy_store(lib, field, profile))
        from soundbox.rekordbox_analysis_store import shared_root
        if (not isinstance(store,native.SourceMetadataFieldStore)
                or str(store.database)!=save['scope']['source']
                or store.authority.database!=save['scope']['source']
                or store.authority.library_id!=save['scope']['library_id']
                or store.authority.field!=field or store.authority.profile!=profile
                or store.root!=shared_root(self.controller.tags.data_root,lib.source,lib.source_library_id)):
            raise WriteProofError('Complete metadata Save lost its exact source/field transaction owner')
        store._accepted()
        return store

    def _stores_for_save(self, lib, save):
        """Reload every requested permission before dispatch or acknowledgement."""
        return {row['field']: self._store(lib, row['field'], save) for row in save['fields']}

    def _profile_readback(self, save, raw, stores):
        profiles = {analysed_switch.PROFILE: analysed_switch, ordinary.PROFILE: ordinary,
                    ordinary_related.PROFILE: ordinary_related}
        selected_profiles = {row['profile']: row['field'] for row in save['fields'] if row['profile'] in profiles}
        if not selected_profiles:return raw
        selected_raw = {key: raw[key] for key in ('ID', 'UUID', 'FolderPath')}
        for row in save['fields']:
            contract = fields.field_contract(row['field'])
            selected_raw[contract.column] = fields.raw_value(row['field'], raw)
        binding = save['binding']
        result = dict(raw)
        for profile, field in selected_profiles.items():
            eligibility = stores[field].observe_profile_eligibility(
                binding['native_id'], binding['track_uuid'], binding['path'], selected_raw=selected_raw)
            if type(eligibility) is not dict or set(eligibility) != set(profiles[profile].ELIGIBILITY_COLUMNS):
                raise WriteProofError('Profile observation returned an unknown eligibility envelope')
            if any(column in result and not fields.same_raw(result[column], value)
                   for column, value in eligibility.items()):
                raise WriteProofError('The native metadata eligibility changed during readback')
            result.update(eligibility)
        return result

    def enqueue(self, track_id, changes, *, catalogs=None, observations=None):
        c = self.controller; w = c.window
        if c.admission.enabled and not c.admission.capturing:
            return c.admission.enqueue(track_id, changes, catalogs=catalogs, observations=observations)
        if self.factory is None and self.profile_factory is None:
            w._flash_status('Saving these fields is unavailable for this library', 12)
            return False
        try:
            if type(changes) is not dict or not changes:raise ValueError('A complete metadata Save is required')
            if getattr(c, 'permission_change_pending', False):
                raise ValueError('Finishing a metadata permission change')
            if c.queue_error():raise ValueError(c.queue_error())
            if (c.closing or w._shutting_down or w._state_maintenance or getattr(w, '_state_publication', False)
                    or c._state_commit_pending):raise ValueError('Library operation in progress')
            lib = w.lib
            if not lib or lib.source_kind != 'rekordbox-db' or not c.tags.verified:
                raise ValueError('Refresh the native library before editing metadata')
            track = lib.tracks_by_id.get(track_id)
            if (track is None or not track.source_uuid or track_id in lib.source_binding_issues
                    or track.imported):raise ValueError('Refresh the native song identity before editing metadata')
            if any((job['source'], job['library_id']) != (str(lib.source), lib.source_library_id) for job in c.pending):
                raise ValueError('Switch to the original library to finish its metadata saves')
            if len(c.pending) >= 256:raise ValueError('Wait for pending metadata saves to finish')
            scope = source_truth.scope(lib)
            binding = dict(local_id=track_id, native_id=track.native_id, track_uuid=track.source_uuid,
                           path=track.source_native_path or str(track.path))
            contracts = {field.editor: field for field in fields.FIELDS}
            before = dict(settings=w.settings, titles=w.titles, overrides=w.overrides)
            text = {field: changes[field] for field in ('title', 'artist') if field in changes}
            staged_text = None
            if text:
                if any(not is_save(job) for job in c.pending):
                    raise ValueError('Finish the earlier Title and Artist saves before this complete Save')
                staged_text = c.stage_legacy_changes(track_id, text)
                if not staged_text:return False
                wanted = set(text) | {row['field'] for row in staged_text['jobs']}
                changes = {**{field: staged_text['effective'][field] for field in ('title', 'artist') if field in wanted},
                           **{field: value for field, value in changes.items() if field not in text}}
            current_raw = raw_track(track)
            selected_raw = current_raw if observations is None else observations
            for editor in changes:
                contract = contracts.get(editor)
                if contract is None:raise ValueError('Saving this field is unavailable')
                if not fields.same_raw(fields.raw_value(contract.name, selected_raw),
                                       fields.raw_value(contract.name, current_raw)):
                    raise ValueError('The song information changed; reopen Track information before saving')
            profiles = self._profiles(lib, track, [contracts[editor].name for editor in changes])
            if self.available is not None and not self.available(lib,profiles):
                raise WriteProofError('Saving these fields is unavailable for this library')
            info = w.settings.get('track_info', {}); prior_tokens = w.settings.get(TOKENS, {})
            overlays, tokens = saves.capture_overlays(info, prior_tokens, track_id, changes)
            prior = [job['request'] for job in c.pending if is_save(job)]
            save = saves.build(scope, binding, changes, selected_raw, profiles=profiles,
                               overlays=overlays, related_names=related_names(track), predecessors=prior,
                               catalogs=lib.source_metadata_catalogs if catalogs is None else catalogs,
                               curation=staged_text['curation'] if staged_text else None)
            job = dict(format=FORMAT, id=save['id'], source=scope['source'], library_id=scope['library_id'],
                       **binding, field='save', value='', request=save, retry=False, error='')
            queue = [*c.pending, job]
            from .metadata_controller import KEY, _validate_queue
            _validate_queue(queue)
        except (ValueError, KeyError, TypeError, AttributeError, WriteProofError) as error:
            w._flash_status(str(error), 12); return False
        staged = {**(staged_text['settings'] if staged_text else before['settings']), KEY: queue, TOKENS: tokens}
        w.settings = staged
        if staged_text:w.titles=staged_text['titles'];w.overrides=staged_text['overrides']
        staged_roots=dict(settings=w.settings,titles=w.titles,overrides=w.overrides)
        if c.admission.capturing:
            c.admission.capture_plan(before)
            return True
        if not w._save_state():
            current = w.settings
            if current is staged:w.settings = before['settings']
            else:
                restored = dict(current)
                for key in set(staged) | set(before['settings']):
                    if key in staged and current.get(key) is staged[key]:
                        if key in before['settings']:restored[key] = before['settings'][key]
                        else:restored.pop(key, None)
                w.settings = restored
            for name in ('titles','overrides'):
                if getattr(w,name) is staged_roots[name]:setattr(w,name,before[name])
            return False
        if text:w._build_artist_registry()
        else:w._invalidate_rows((track_id,))
        reload = getattr(w, '_reload_current_view', None)
        if reload:QTimer.singleShot(0, w, reload)
        c.status('Metadata saves pending'); c.schedule(); return True

    def stage_analysis_key(self, track, value, capture, audio):
        """Stage the existing Key Save with its Analyze-time raw/profile owner.

        The analysis checkpoint publishes this queue and its detector result
        together. This method performs no save, source mutation or dispatch.
        """
        c = self.controller
        w = c.window
        lib = w.lib
        if (lib is None or lib.source_kind != 'rekordbox-db' or not c.tags.verified
                or track.imported or not track.source_uuid or c.queue_error()
                or len(c.pending) >= 256 or getattr(c, 'permission_change_pending', False)):
            raise ValueError('Key saving is unavailable for this library')
        raw = raw_track(track)
        if not fields.same_raw(raw.get('KeyID'), capture['key_raw']):
            raise ValueError('The saved Key changed after Analyze; the newer value is preserved')
        profiles = self._profiles(lib, track, ('key',))
        if profiles != {'key': capture['key_profile']}:
            raise ValueError('The Key save permission changed during analysis')
        if self.available is not None and not self.available(lib, profiles):
            raise WriteProofError('Saving Key is unavailable for this library')
        if lib.source_metadata_catalogs.get('key') != capture['catalogs'].get('key'):
            raise ValueError('The native Key catalog changed during analysis')
        info = w.settings.get('track_info', {})
        overlays, tokens = saves.capture_overlays(info, w.settings.get(TOKENS, {}), track.track_id, ('key',))
        binding = dict(local_id=track.track_id, native_id=track.native_id,
            track_uuid=track.source_uuid, path=track.source_native_path or str(track.path))
        save = saves.build(source_truth.scope(lib), binding, {'key': value}, raw,
            profiles=profiles, overlays=overlays, related_names=related_names(track),
            predecessors=[job['request'] for job in c.pending if is_save(job)],
            catalogs=capture['catalogs'])
        job = dict(format=FORMAT, id=save['id'], source=str(lib.source), library_id=lib.source_library_id,
            **binding, field='save', value='', request=save, retry=False, error='', analysis_audio=deepcopy(audio))
        from .metadata_controller import KEY, _validate_queue
        queue = [*c.pending, job]
        _validate_queue(queue)
        w.settings[KEY] = queue
        w.settings[TOKENS] = tokens

    def pump(self, job):
        c = self.controller; w = c.window
        if self.factory is None and self.profile_factory is None:
            c.fail(job, 'Saving these fields is unavailable for this library'); return
        repository = getattr(w, '_state_repository', None)
        if repository is None:
            c.fail(job, 'Complete metadata Saves require the current canonical repository'); return
        lib = w.lib; epoch = c._truth_epoch(); scope = c._truth_source_context()
        if not c.tags.verified:
            c.status('Refresh the native library before saving metadata',attention=True);return
        if scope != (job['source'], 'rekordbox-db', job['library_id']):
            c.status('Switch to the original library to finish its metadata saves', attention=True); return
        bindings_owner = w.settings.get(shared_imports.BINDINGS)
        bindings = deepcopy(bindings_owner) if bindings_owner is not None else None
        from .metadata_controller import ACKS, KEY
        path = ('settings', KEY, 0, 'request')
        save = job['request']
        capture = not all(row['noop'] or row['request'] is not None for row in save['fields'])

        def current():
            track = w.lib.tracks_by_id.get(job['local_id']) if w.lib is not None else None
            return (c._truth_epoch() == epoch and c._truth_source_context() == scope and w.lib is lib
                    and track is not None and (track.native_id, track.source_uuid,
                        track.source_native_path or str(track.path)) == (job['native_id'], job['track_uuid'], job['path'])
                    and job['local_id'] not in w.lib.source_binding_issues
                    and c._retains(job) == 0 and w.settings.get(shared_imports.BINDINGS) is bindings_owner
                    and c.tags.verified
                    and not c.closing and not w._shutting_down and not w._state_maintenance)

        def perform_work():
            if 'analysis_audio' in job:
                from soundbox.reanalysis import verify_audio
                verify_audio(job['path'], job['analysis_audio'])
            if not current():raise WriteProofError('The complete metadata Save owner changed')
            try:assert_rekordbox_closed()
            except WriteProofError as error:
                if str(error) == 'Close rekordbox and its background agent before editing':return dict(waiting=True)
                raise
            proof = repository.verify_selected_values({path: save})
            if not current() or not repository.current_verification(proof):return dict(recheck=True)
            if self.permission_preparer is not None:
                self.permission_preparer(lib, save, area=repository.area,
                    guard=lambda: self._require_owner(current, repository, proof, path, save))
            stores = self._stores_for_save(lib, save)
            # The explicit factory may reconcile only this Save's own journal.
            # Normal startup authority discovery remains independently guarded.
            from soundbox.rekordbox_analysis_store import shared_root
            from soundbox.rekordbox_metadata_store import _read_json
            journal = shared_root(c.tags.data_root, lib.source, lib.source_library_id) / 'transaction.json'
            if journal.exists() or journal.is_symlink():
                record = _read_json(journal)
                if record.get('format') in native.FORMATS:
                    request = record.get('request')
                    matches = [row for row in save['fields'] if row['request'] is not None
                               and _digest(row['request']) == _digest(request)]
                    if len(matches) != 1:
                        raise WriteProofError('Another metadata operation needs recovery before this Save')
                    store = stores[matches[0]['field']]
                    store.recover()
            c.tags._recover_pending(lib)
            if capture:
                requests = {}; preceding = []
                for row in save['fields']:
                    if row['noop']:continue
                    store = stores[row['field']]
                    requests[row['field']] = store.capture_request(job['native_id'], job['track_uuid'], job['path'],
                        row['field'], row['value'], row['expected'], raw_expected=row['raw_expected'], operation_id=row['operation_id'],
                        preceding=tuple(preceding),
                        assertions=confirmed_assertions(save),
                        **({'expected_catalog': row['catalog']} if row['catalog'] is not None else {}))
                    preceding.append(requests[row['field']])
                if not current() or not repository.current_verification(proof):return dict(recheck=True)
                return dict(captured=saves.freeze_requests(save, requests))
            row, proof = saves.durable_next_field(save, repository, path)
            if row is None:raise WriteProofError('Complete metadata Save has no current field')
            if not current() or not repository.current_verification(proof):return dict(recheck=True)
            written = None; retirement = None
            if not row['noop']:
                store = stores[row['field']]
                if not current() or not repository.current_verification(proof):return dict(recheck=True)
                following = tuple(item['request'] for item in save['fields'][save['cursor']+1:] if not item['noop'])
                assertions = confirmed_assertions(save)
                if 'analysis_audio' in job:
                    from soundbox.reanalysis import check_audio_epoch
                    check_audio_epoch(job['path'], job['analysis_audio'])
                written = store.apply(row['request'], **({'following': following} if following else {}),
                                      **({'assertions': assertions} if assertions else {}))
                if 'analysis_audio' in job:
                    check_audio_epoch(job['path'], job['analysis_audio'])
                retirement = store.retirement_entry(row['request'])
            library = c._readback(lib)
            if bindings is not None:library = shared_imports.project(library, bindings, unavailable={})
            if ((str(library.source), library.source_kind, library.source_library_id) != scope
                    or job['local_id'] in library.source_binding_issues):
                raise WriteProofError('Metadata readback lost its exact native source/song binding')
            matches = [track for track in library.tracks_by_id.values()
                       if (track.native_id, track.source_uuid, track.source_native_path or str(track.path)) ==
                       (job['native_id'], job['track_uuid'], job['path'])]
            if len(matches) != 1:raise WriteProofError('Metadata readback needs one exact native song')
            track = matches[0]; raw = raw_track(track)
            stores = self._stores_for_save(lib, save)
            raw = self._profile_readback(save, raw, stores)
            return dict(library=library, track=track, raw=raw, written=written if written is not None else raw,
                        names=related_names(track), retirement=retirement,
                        pin_index=source_truth.prepare_pin_index(library))

        def work():
            try:
                return perform_work()
            except VerificationChanged:
                return dict(recheck=True)
            except StateChangedError as error:
                return dict(state_attention=str(error))

        def completed(worker):
            if not current():return
            if worker.error:
                c.fail(job, worker.error); return
            result = worker.result
            if result.get('state_attention'):
                # A failure report must not republish stale GUI roots over the
                # newer canonical intent that stopped this source operation.
                c._state_commit_error = 'Saved library changed; reload before retrying metadata edits'
                c.timer.stop()
                c._release_readback_group()
                c.status(c._state_commit_error, attention=True)
                return
            if result.get('waiting'):
                c.not_before = time.monotonic() + 2
                c.status('Metadata pending — quit rekordbox to save', attention=True); c.schedule(); return
            if result.get('recheck'):
                c.not_before = time.monotonic() + .1; c.schedule(); return
            prior = w.settings; prior_titles=w.titles; prior_artists=w.overrides; queue = list(c.pending)
            if 'captured' in result:
                queue[0] = {**job, 'request': result['captured'], 'retry': False}
                w.settings = {**prior, KEY: queue}
                group = _Publication(job, epoch, scope); c._readback_group = group; c._reserve_readback_group(group)
                c._commit_background_state({'settings': prior}, {('settings', KEY): queue},
                    committed=lambda: self._committed(), failed=lambda: c.fail(job, 'The complete metadata request set could not be saved'),
                    message='The complete metadata request set needs storage attention')
                return
            try:
                track = w.lib.tracks_by_id.get(job['local_id'])
                if track is None or raw_track(track)['UUID'] != job['track_uuid']:
                    raise WriteProofError('The selected song changed before metadata acknowledgement')
                row = saves.next_field(save)
                scalar = None
                if row['field'] in ('title','artist'):
                    scalar = {key:value for key,value in job.items() if key!='format'}
                    scalar.update(id=row['operation_id'],field=row['field'],value=row['value'],request=row['request'])
                    if row['curation'] is not None:scalar['curation']=row['curation']
                    companion = c._expected_companion(scalar)
                    if (companion and getattr(result['track'],'name' if companion[0]=='title' else 'artist')!=companion[1]
                            and not c._future_companion(scalar,companion[0],result['track'])):
                        raise WriteProofError('The preserved '+companion[0]+' differs from rekordbox; its source needs reconciliation')
                updated, info, tokens = saves.acknowledge(save, scope=save['scope'], binding=save['binding'],
                    observed_raw=result['raw'], written_raw=result['written'], related_names=result['names'],
                    info=w.settings.get('track_info', {}), tokens=w.settings.get(TOKENS, {}),
                    observed_catalogs=result['library'].source_metadata_catalogs)
                queue[0] = {**job, 'request': updated, 'retry': False}
                for index, pending in enumerate(queue[1:], 1):
                    if is_save(pending):
                        successor = saves.resolve_predecessor(pending['request'], updated)
                        if successor is not pending['request']:queue[index] = {**pending, 'request': successor}
                if updated['cursor'] == len(updated['fields']):queue.pop(0)
                from .metadata_controller import _validate_queue
                _validate_queue(queue)
                ledger = w.settings.get(ACKS, [])
                ticket = result['retirement'] if isinstance(result['retirement'], NativeAck) else None
                if result['retirement'] is not None and ticket is None:
                    native.validate_retirement(result['retirement'])
                    if len(ledger) >= 256:raise WriteProofError('Metadata receipt retirement queue is full')
                    ledger = [*ledger, dict(entry=result['retirement'], error='')]
                w.settings = {**prior, KEY: queue, 'track_info': info, TOKENS: tokens, ACKS: ledger}
                replacements = {('settings', KEY): queue, ('settings', 'track_info'): info,
                                ('settings', TOKENS): tokens, ('settings', ACKS): ledger}
                removals = []
                if scalar is not None:
                    retired = row['overlay']['present'] and row['field'] not in info.get(job['local_id'],{})
                    identity = c.stage_text_ack(scalar,result['track'],queue,result['library'],
                        retire_legacy_overlay=False,retired_overlay=retired)
                    if identity is not None:
                        from soundbox import alias_intents
                        replacements[('settings',alias_intents.ORIGINS,identity)] = w.settings[alias_intents.ORIGINS][identity]
                    missing=object();local=job['local_id']
                    for name,old,values in (('title_overrides',prior_titles,w.titles),('artist_overrides',prior_artists,w.overrides)):
                        value=values.get(local,missing)
                        if value==old.get(local,missing):continue
                        if value is missing:removals.append((name,local))
                        else:replacements[(name,local)]=value
                c._stage_ack_source_curation(result['library'], replacements, removals, pin_index=result['pin_index'])
            except (ValueError, KeyError, TypeError, AttributeError, WriteProofError) as error:
                w.settings = prior; w.titles=prior_titles;w.overrides=prior_artists
                c.fail(job, 'Native metadata needs acknowledgement reconciliation: ' + str(error)); return
            group = _Publication(job, epoch, scope); c._readback_group = group; c._reserve_readback_group(group)
            def committed():
                c.admission.note_ack(updated, result['library'], result['written'])
                self._committed()
                if not c.closing and not w._shutting_down:
                    if bindings_owner is None:w._publish_metadata_library(result['library'], (job['local_id'],))
                    else:w._publish_metadata_library(result['library'], (job['local_id'],),
                            projected_bindings_owner=bindings_owner, projected_scope=(job['source'], job['library_id']))
            c._commit_background_state(dict(settings=prior,titles=prior_titles,overrides=prior_artists), replacements, removals=removals,
                committed=committed, verified_library=result['library'], native_acks=(ticket,) if ticket else (),
                failed=lambda: c.fail(job, 'Native metadata saved; canonical acknowledgement needs storage attention'),
                message='Native metadata saved; complete acknowledgement needs storage attention')
        if not c.tags._run_source_job('metadata', work, completed):c.timer.start(2000)

    def _committed(self):
        c = self.controller; c._release_readback_group(); c.not_before = 0
        c.status('Metadata saves pending' if c.pending else ''); c.schedule()

    @staticmethod
    def _require_owner(current, repository, proof, path, save):
        if not current() or not repository.current_verification(proof):
            raise WriteProofError('The selected metadata Save owner changed')
        fresh = repository.verify_selected_values({path: save})
        if not current() or not repository.current_verification(fresh):
            raise WriteProofError('The durable metadata Save changed before permission publication')


def validate_retirement(entry):
    if not isinstance(entry, dict):raise RecoveryRequired('Invalid metadata receipt retirement intention')
    if entry.get('format') in (native.RETIREMENT_FORMAT, native.RETIREMENT_FORMAT_V2, native.RETIREMENT_FORMAT_V3, native.RETIREMENT_FORMAT_V4, native.RETIREMENT_FORMAT_V5):return native.validate_retirement(entry)
    from soundbox.rekordbox_metadata_store import validate_retirement as legacy
    return legacy(entry)


def retire_receipt(controller, entry, index):
    from .metadata_controller import ACKS
    if entry.get('format') in (native.RETIREMENT_FORMAT, native.RETIREMENT_FORMAT_V2, native.RETIREMENT_FORMAT_V3, native.RETIREMENT_FORMAT_V4, native.RETIREMENT_FORMAT_V5):
        repository = controller.window._state_repository
        path = ('settings', ACKS, index, 'entry')
        proof = repository.verify_selected_values({path: entry})
        return native.retire_acknowledged_receipt(controller.tags.data_root, entry,
            repository=repository, verification=proof, acknowledgement_path=path)
    from soundbox.rekordbox_metadata_store import retire_acknowledged_receipt
    return retire_acknowledged_receipt(controller.tags.data_root, entry)

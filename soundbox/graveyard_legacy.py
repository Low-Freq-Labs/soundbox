"""Explicit legacy history adoption from original terminal operation bytes.

This pure transformation grants display suppression only. Its caller owns fresh
closed-state capture, exact source identity and durable canonical publication;
neither constructing a record nor finding one grants a removal/recovery API.
"""
from copy import deepcopy
from collections import Counter
import hashlib
import json
from uuid import UUID

from .rekordbox_write import _digest, WriteProofError


FORMAT = 'soundbox-graveyard-legacy-disposal-v1'
_LEGACY = {'operation_id', 'path', 'trash', 'kept', 'plan_sha256'}
_FIELDS = _LEGACY | {'format', 'source', 'source_kind', 'library_id', 'local_id',
    'native_id', 'uuid', 'native_path', 'legacy_sha256', 'source_file_id',
    'selection_sha256', 'result_sha256', 'import_aliases'}


def _text(value, *, empty=False):
    return type(value) is str and '\0' not in value and (empty or bool(value))


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def _path(value):
    # Supported native/import paths are POSIX. Keep this lexical validation
    # allocation-light because row/controller filters recheck every receipt.
    return _text(value) and value.startswith('/') and '..' not in value.split('/')


def _file_id(value):
    return (type(value) is list and len(value) == 2
        and all(type(n) is int and n >= 0 for n in value))


def _uuid(value):
    try:
        return _text(value) and str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _legacy(record):
    return (type(record) is dict and set(record) == _LEGACY
        and _uuid(record['operation_id']) and _path(record['path'])
        and _text(record['trash'], empty=True) and type(record['kept']) is bool
        and _sha(record['plan_sha256']))


def record_key(record):
    """Validate compact adopted evidence independently of any active library."""
    if (type(record) is not dict or set(record) != _FIELDS or record['format'] != FORMAT
            or record['source_kind'] != 'rekordbox-db' or not _path(record['source'])
            or any(not _text(record[k]) for k in ('library_id', 'local_id', 'native_id'))
            or not _legacy({k: record[k] for k in _LEGACY})
            or any(not _sha(record[k]) for k in ('legacy_sha256', 'selection_sha256', 'result_sha256'))
            or not _file_id(record['source_file_id'])
            or record['uuid'] != '' and not _uuid(record['uuid'])
            or record['native_path'] is not None and not _path(record['native_path'])
            or type(record['import_aliases']) is not list or len(record['import_aliases']) > 10000
            or any(not _path(path) for path in record['import_aliases'])
            or record['import_aliases'] != sorted(set(record['import_aliases']))
            or record['import_aliases'] and (record['uuid'] or not record['kept'])
            or record['uuid'] == '' and record['native_id'] != record['local_id']):
        raise ValueError('Invalid adopted legacy disposal history')
    if _digest({record['local_id']: {k: record[k] for k in _LEGACY}}) != record['legacy_sha256']:
        raise ValueError('Adopted history differs from its preserved legacy key/value')
    return 'legacy-terminal:' + _digest(record)


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Ambiguous original removal metadata')
        result[key] = value
    return result


def _document(raw, limit):
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        raise ValueError('Original removal metadata exceeds its bound')
    value = json.loads(raw, object_pairs_hook=_pairs)
    if type(value) is not dict:
        raise ValueError('Invalid original removal metadata')
    return value


def _import_aliases(plan, selected):
    """The original kept-file proof may name an imported file's other spelling.

    This is not the selected import's missing native_path. The committed plan
    independently recorded an unselected native row resolving to this exact
    canonical file, which is why it kept the file in the first place.
    """
    if selected['uuid'] or not selected.get('keep_file', False):
        return []
    retained = plan.get('retained', [])
    if type(retained) is not list:
        raise ValueError('Invalid original shared-file retention')
    matches = [r for r in retained if isinstance(r, dict) and r.get('path') == selected['path']]
    if not matches:
        return []
    if len(matches) != 1:
        raise ValueError('Ambiguous original shared-file retention')
    missing = plan.get('missing', [])
    if (selected['native_active'] or type(selected.get('missing', False)) is not bool
            or selected.get('missing', False) or type(missing) is not list
            or selected['path'] in missing or any(a['path'] == selected['path'] for a in plan['audio'])):
        raise ValueError('Conflicting original shared-file disposition')
    references = matches[0].get('references')
    if type(references) is not list or not 1 <= len(references) <= 10000:
        raise ValueError('Shared-file retention lacks exact native references')
    targets = {target['id'] for target in plan['targets']}
    aliases = set(); seen = set()
    for ref in references:
        if not isinstance(ref, dict):
            raise ValueError('Invalid original shared-file reference')
        row = ref.get('row')
        if (not isinstance(row, dict) or not _text(ref.get('id')) or not _uuid(ref.get('uuid'))
                or (row.get('ID'), row.get('UUID')) != (ref['id'], ref['uuid'])
                or type(row.get('rb_local_deleted')) is not int or row['rb_local_deleted'] != 0
                or not _path(row.get('FolderPath')) or ref['id'] in seen or ref['id'] in targets):
            raise ValueError('Shared-file reference differs from its original native row')
        seen.add(ref['id']); aliases.add(row['FolderPath'])
    return sorted(aliases - {selected['path']})


def adopt(existing, scope, source_file_id, plan_bytes, result_bytes):
    """Return detached history with independently proved display-only receipts.

    source_file_id is the original operation's historical identity, not a fresh
    write guard or a claim that kernel device numbers survive a reboot.
    Invoke explicitly per original operation. Old records stay byte-equivalent;
    missing raw-native facts stay None. No source, audio, archive, Trash, authority
    or state repository is opened, and no current source is inferred from IDs.
    """
    if (type(existing) is not dict or type(scope) is not dict
            or set(scope) != {'source', 'kind', 'library_id'} or scope['kind'] != 'rekordbox-db'
            or not _path(scope['source']) or not _text(scope['library_id']) or not _file_id(source_file_id)):
        raise ValueError('Legacy history requires an exact captured native source')
    plan = _document(plan_bytes, 64 * 1024 * 1024)
    result = _document(result_bytes, 4 * 1024 * 1024)
    authority = plan.get('authority')
    operation = plan.get('operation_id')
    expected = (scope['source'], scope['library_id'], source_file_id)
    plan_sha = hashlib.sha256(plan_bytes).hexdigest()
    if (plan.get('format') != 'soundbox-native-removal-v1' or not _uuid(operation)
            or type(authority) is not dict
            or (authority.get('database'), authority.get('library_id'), plan.get('source_file_id')) != expected
            or result.get('format') != plan['format'] or result.get('operation_id') != operation
            or (result.get('source'), result.get('library_id'), result.get('source_file_id')) != expected
            or not _file_id(plan.get('source_file_id')) or not _file_id(result.get('source_file_id'))
            or result.get('outcome') != 'committed' or result.get('plan_sha256') != plan_sha
            or plan.get('native_only', False) is not False or result.get('native_only', False) is not False):
        raise ValueError('Legacy history lacks its exact committed removal operation')
    selections = plan.get('selections'); targets = plan.get('targets'); audio = plan.get('audio')
    if (type(selections) is not list or not 1 <= len(selections) <= 10000
            or type(targets) is not list or type(audio) is not list or type(result.get('trash')) is not dict):
        raise ValueError('Invalid original removal selection')
    selected_ids = set(); native_ids = set(); target_rows = {}
    for target in targets:
        if (type(target) is not dict or set(target) != {'id', 'uuid', 'path'}
                or not _text(target['id']) or not _uuid(target['uuid']) or not _path(target['path'])
                or target['id'] in target_rows):
            raise ValueError('Ambiguous original native removal target')
        target_rows[target['id']] = target
    # Use the writer's original confirmation recipe, including its legacy
    # selection shape; adding a missing native_path would invalidate consent.
    from .rekordbox_removal_store import RemovalAuthority, confirmation
    try:
        RemovalAuthority(**authority)
        selected_sha = confirmation(plan)
    except (TypeError, KeyError, ValueError, WriteProofError) as exc:
        raise ValueError('Invalid original removal confirmation') from exc
    if result.get('selection_sha256') != selected_sha:
        raise ValueError('Legacy history differs from its confirmed selection')
    staged = []
    for selected in selections:
        if (type(selected) is not dict or not _text(selected.get('id')) or not _text(selected.get('native_id'))
                or not _path(selected.get('path')) or type(selected.get('native_active')) is not bool
                or type(selected.get('keep_file', False)) is not bool
                or selected.get('uuid') != '' and not _uuid(selected.get('uuid'))
                or selected['id'] in selected_ids or selected['native_id'] in native_ids):
            raise ValueError('Ambiguous original removal identity')
        selected_ids.add(selected['id']); native_ids.add(selected['native_id'])
        target = target_rows.get(selected['native_id'])
        if (bool(target) != selected['native_active']
                or target and target['uuid'] != selected['uuid']
                or not selected['uuid'] and selected['native_id'] != selected['id']):
            raise ValueError('Original removal target differs from its selection')
        raw = selected.get('native_path')
        if 'native_path' in selected and not _path(raw):
            raise ValueError('Invalid recorded raw native path')
        if target:
            if raw is not None and raw != target['path']:
                raise ValueError('Conflicting original raw native paths')
            raw = target['path']
        legacy = existing.get(selected['id'])
        if legacy is None:
            continue
        # Other operations and unknown formats are retained, never adopted by
        # accidental same-ID/path agreement with this operation's selections.
        if not _legacy(legacy) or legacy['operation_id'] != operation:
            continue
        if (legacy['plan_sha256'] != plan_sha or legacy['path'] != selected['path']
                or legacy['trash'] != result['trash'].get(selected['path'], '')
                or legacy['kept'] != selected.get('keep_file', False)):
            raise ValueError('Saved legacy disposal differs from its original terminal evidence')
        record = dict(legacy, format=FORMAT, source=scope['source'], source_kind=scope['kind'],
            library_id=scope['library_id'], local_id=selected['id'], native_id=selected['native_id'],
            uuid=selected['uuid'], native_path=raw, legacy_sha256=_digest({selected['id']: legacy}),
            source_file_id=list(source_file_id), selection_sha256=selected_sha,
            result_sha256=hashlib.sha256(result_bytes).hexdigest(), import_aliases=_import_aliases(plan, selected))
        staged.append((record_key(record), record))
    if set(target_rows) != {s['native_id'] for s in selections if s['native_active']}:
        raise ValueError('Original removal has unrelated native targets')
    output = deepcopy(existing)
    for key, record in staged:
        if key in output and output[key] != record:
            raise ValueError('Adopted legacy history changed')
        output[key] = record
    return output


def issue_bindings(library, settings):
    """Detach unique known identities behind this source's unavailable imports.

    Projection flags deliberately removed imports as well as changed identities.
    Keep the issue itself intact; only exact terminal evidence can explain it.
    Unknown/ambiguous issue identities cannot be assumed unrelated to history.
    """
    from .native_identity import Binding
    from .shared_imports import BINDINGS
    result: dict[str, tuple[str, str, str, str] | None] = {local: None for local in library.source_binding_issues}
    if not result:
        return result
    values = settings.get(BINDINGS, [])
    if not isinstance(values, list):
        return result
    bindings = []
    locals_seen: Counter[str] = Counter(); natives_seen: Counter[str] = Counter(); uuids_seen: Counter[str] = Counter()
    for value in values:
        if not isinstance(value, dict):
            return result
        if (value.get('source'), value.get('library_id')) != (str(library.source), library.source_library_id):
            continue
        try:
            binding = Binding(**value); binding.validate()
        except (TypeError, ValueError, WriteProofError):
            return result
        bindings.append(binding)
        locals_seen[binding.local_id] += 1; natives_seen[binding.native_id] += 1; uuids_seen[binding.native_uuid] += 1
    for binding in bindings:
        if (binding.local_id in result and locals_seen[binding.local_id] == 1
                and natives_seen[binding.native_id] == 1 and uuids_seen[binding.native_uuid] == 1):
            result[binding.local_id] = (binding.native_id, binding.native_uuid, binding.canonical,
                                       binding.native_path or binding.canonical)
    return result


def explained_issues(record, library, issues, imported):
    """Pure identity checks shared by terminal display receipt matchers."""
    for local in library.source_binding_issues:
        binding = issues.get(local) if issues is not None else None
        if binding is None:
            return False
        native, uid, canonical, raw = binding
        if (local in (record['local_id'], record['native_id'])
                or native in (record['local_id'], record['native_id']) or uid == record['uuid']):
            if (local != record['local_id'] or binding != (record['native_id'], record['uuid'],
                                                          record['path'], record['native_path'])):
                return False
            # Projection withholds unavailable imports, so the Library alone
            # cannot reveal a newer relink. Require the current saved records.
            if not isinstance(imported, dict):
                return False
            current = imported.get(local)
            if current is not None:
                paths = {record['path'], record['native_path'], *record.get('import_aliases',[])}
                if not record['kept'] and record['trash']:
                    paths.add(record['trash'])  # exact terminal output, never a guessed Trash path
                if not isinstance(current, dict) or type(current.get('path')) is not str or current['path'] not in paths:
                    return False
    return True


def matches(record, key, existing, library, *, verified, identities, issues=None, imported=None):
    """Match only adopted display evidence; never manufacture curation pins."""
    try:
        if key != record_key(record):
            return False
        if (str(library.source), library.source_kind, library.source_library_id) != (
                record['source'], record['source_kind'], record['library_id']):
            return False
        legacy = existing.get(record['local_id'])
        # record_key already validated and digested the exact copied old fields
        # together with their original logical key. Equality checks the current
        # preserved value directly, without repeating its path/UUID/hash work.
        if (not isinstance(legacy, dict)
                or any(type(legacy.get(k)) is not type(record[k]) for k in _LEGACY)
                or legacy != {k: record[k] for k in _LEGACY}):
            return False
    except (ValueError, TypeError, KeyError):
        return False
    local = record['local_id']; native = record['native_id']; uid = record['uuid']
    current = library.tracks_by_id.get(local)
    if current is None:
        # A reappearing identity under another logical alias must win over old
        # absence, including UUID-preserving native-ID replacement.
        native_ids, uuids = identities
        return bool(verified and native not in native_ids and (not uid or uid not in uuids)
            and explained_issues(record, library, issues, imported))
    if local in library.source_binding_issues:
        return False
    if (current.track_id != local or (current.native_id, current.source_uuid) != (native, uid)):
        return False
    raw = record['native_path']
    if not uid:
        return bool(current.imported and not current.source_native_id and not current.source_native_path
            and (str(current.path) == record['path'] or str(current.path) == raw
                 or str(current.path) in record['import_aliases']))
    return bool(not current.imported and raw is not None
        and (current.source_native_path or str(current.path)) == raw
        and (not current.source_native_path or str(current.path) == record['path']))

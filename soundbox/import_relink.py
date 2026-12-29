"""Transfer local saved music across a proved recording move, preserving recovery evidence."""
from uuid import UUID, uuid5

from . import analysis, analysis_jobs, prep_edits, shared_imports
from .rekordbox_write import WriteProofError


def check_originals(settings, moves, data_root):
    """Keep the original operation key if a move would orphan recovery evidence."""
    from . import media_conversion_jobs
    from .media_transition import require_original_import

    queue = settings.get(shared_imports.KEY, [])
    try:
        shared_imports.validate(queue)
        for job in queue:
            selected = [item for item in job['tracks'] if (item['id'], item['path']) in moves]
            if selected:
                # Old acknowledgements were indexed by the pre-conversion path,
                # while the pending registration already points at the target.
                # Never drop or inherit that digest by moving either endpoint.
                endpoints = {name for item in selected for name in
                             (item['path'], moves[item['id'], item['path']])}
                saved = settings.get(media_conversion_jobs.DONE, {})
                if not isinstance(saved, dict):
                    raise ValueError('Saved media receipts need attention before repairing this location')
                operation = UUID(job['id'])
                for original, receipt in saved.items():
                    if not isinstance(original, str) or not isinstance(receipt, dict):
                        raise ValueError('Invalid saved media receipt')
                    target = receipt.get('target')
                    if not isinstance(target, str) or not isinstance(receipt.get('operation_id'), str):
                        raise ValueError('Invalid saved media receipt identity')
                    if original in endpoints or target in endpoints:
                        if receipt['operation_id'] == str(uuid5(operation, original)):
                            raise ValueError('Repair would detach an existing import from its audio proof')
                require_original_import(data_root, dict(job, tracks=selected),
                                        settings.get(media_conversion_jobs.KEY, []), retiring=True)
    except WriteProofError as exc:
        raise ValueError(str(exc)) from exc


def prepare(settings, track_id, old_path, new_path, digest, epoch, scope, *, keep_old=False):
    """Return current settings with exact local owners moved, or preserve/refuse.

    The caller independently proves the selected file and persists this result
    with its imported record. Native requests/physical conversion work never move.
    """
    updated = settings

    def replace(key, value):
        nonlocal updated
        if updated is settings:
            updated = dict(settings)
        updated[key] = value

    def same_source(row):
        return (row.get('source'), row.get('library_id')) == scope

    def refuse():
        raise ValueError('Finish or reconcile this track’s pending source work before repairing its location')

    def checked(validate, queue):
        try:
            validate(queue)
        except WriteProofError as exc:
            raise ValueError(str(exc)) from exc

    # Frozen physical/native work retains its original evidence and request.
    for key in ('media_conversion_jobs', 'native_analysis_jobs', 'pending_metadata_edits'):
        queue = settings.get(key, [])
        if not isinstance(queue, list) or any(not isinstance(row, dict) for row in queue):
            raise ValueError('Saved source work needs attention before repairing this location')
        for row in queue:
            ids = row.get('ids', [])
            if not isinstance(ids, list) or any(type(value) is not str for value in ids):
                raise ValueError('Saved source work needs attention before repairing this location')
            selected = (row.get('track_id') == track_id or row.get('local_id') == track_id
                        or track_id in ids)
            if selected and row.get('path') == old_path:
                refuse()

    for key, validate in ((analysis_jobs.KEY, analysis_jobs.validate),
                          (shared_imports.KEY, shared_imports.validate),
                          (prep_edits.KEY, prep_edits.validate)):
        if key not in settings:
            continue
        queue = settings[key]
        checked(validate, queue)
        changed = None
        for index, row in enumerate(queue):
            matches = ([entry for entry in row['tracks'] if entry['id'] == track_id and entry['path'] == old_path]
                       if key == shared_imports.KEY else
                       [row] if row['track_id'] == track_id and row['path'] == old_path else [])
            if not matches:
                continue
            if not same_source(row):
                refuse()
            if key == shared_imports.KEY:
                if row['request'] is not None or row['bindings'] or row['membership'] is not None:
                    refuse()
                from . import wave_conversion
                receipts = settings.get(wave_conversion.KEY, [])
                if not isinstance(receipts, list):
                    raise ValueError('Saved conversion recovery needs attention before repairing this location')
                for receipt in receipts:
                    wave_conversion.validate_receipt(receipt)
                    if receipt['operation_id'] == row['id'] and receipt['track_id'] == track_id:
                        refuse()
            elif key == prep_edits.KEY:
                if row['prepared'] is not None or row['native_ready'] or row.get('source_uuid'):
                    refuse()
                if row['sha256'] != digest:
                    refuse()
            elif any(row.get(name) not in (None, digest) for name in ('component_sha256', 'waveform_sha256')):
                refuse()
            moved = dict(row)
            if key == shared_imports.KEY:
                moved['tracks'] = [dict(entry, path=new_path)
                                   if entry['id'] == track_id and entry['path'] == old_path else entry
                                   for entry in row['tracks']]
                moved.update(media_refreshes=0, media_ready=False)
            else:
                moved['path'] = new_path
                if key == prep_edits.KEY:
                    moved['epoch'] = list(epoch)
                else:
                    moved['state'] = 'queued'
                    moved.pop('waveform_sha256', None)
                    moved.pop('waveform_epoch', None)
            # The explicit repair retries only this uncaptured local intention.
            moved['error'] = ''
            if changed is None:
                changed = list(queue)
            changed[index] = moved
        if changed is not None:
            checked(validate, changed)
            replace(key, changed)

    results = settings.get('analysis_results', {})
    if not isinstance(results, dict):
        raise ValueError('Saved analysis needs attention before repairing this location')
    old_key, new_key = analysis.result_key(old_path), analysis.result_key(new_path)
    record = results.get(old_key)
    if record is not None:
        if not isinstance(record, dict):
            raise ValueError('Saved analysis needs attention before repairing this location')
        analysis.validate_result(record)
        if record['path'] != old_path or record['sha256'] != digest or record['size'] != epoch[2]:
            raise ValueError('The selected file does not match this track’s saved musical edits')
        moved = dict(record)
        moved.update(path=new_path, epoch=list(epoch))
        analysis.validate_result(moved)
        if new_key != old_key and new_key in results and results[new_key] != moved:
            raise ValueError('The selected file already has independent saved analysis')
        changed_results = dict(results)
        if not keep_old:
            changed_results.pop(old_key)
        changed_results[new_key] = results.get(new_key, moved) if new_key != old_key else moved
        replace('analysis_results', changed_results)
    return updated


def rollback(current, previous, staged):
    """Undo only this failed local transfer, retaining unrelated joined drafts."""
    restored = dict(current)
    missing = object()
    for key in staged:
        before, after = previous.get(key, missing), staged[key]
        if before is after:
            continue
        live = current.get(key, missing)
        if live is after or live == after:
            if before is missing:
                restored.pop(key, None)
            else:
                restored[key] = before
        elif isinstance(before, dict) and isinstance(after, dict) and isinstance(live, dict):
            merged = dict(live)
            for identity in before.keys() | after.keys():
                old, new = before.get(identity, missing), after.get(identity, missing)
                if old is new or merged.get(identity, missing) != new:
                    continue
                if old is missing:
                    merged.pop(identity, None)
                else:
                    merged[identity] = old
            restored[key] = merged
        elif isinstance(before, list) and isinstance(after, list) and isinstance(live, list):
            old_rows, new_rows = ({row['id']: row for row in rows} for rows in (before, after))
            restored[key] = [old_rows.get(row['id'], row)
                             if row == new_rows.get(row['id']) else row for row in live]
    return restored

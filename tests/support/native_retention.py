"""Assertions on generated native recovery directories and durable desktop ACKs."""
import hashlib
import json
import os
from unittest.mock import patch

from soundbox.native_ack import NativeAck, pending_acks
from soundbox.rekordbox_analysis_store import completion_evidence, retire_native_ack
from soundbox.state_repository import StateRepository


def validated_field_markers(case):
    """Observe typed marker validation without relying on retained history."""
    from copy import deepcopy
    from soundbox.rekordbox_metadata_field_store import SourceMetadataFieldStore
    check = SourceMetadataFieldStore._check_marker
    markers = {}

    def observe(store, marker, request):
        check(store, marker, request)
        markers[request['operation_id']] = deepcopy(marker)

    case.enterContext(patch.object(SourceMetadataFieldStore, '_check_marker', observe))
    return markers


def journal_baseline(store):
    record = json.loads(store.journal.read_bytes())
    directory = store.root / 'baselines' / record['baseline_id']
    return directory / 'baseline.db', directory / 'baseline.json', directory / '.sealed'


def acknowledge_analysis(case, store, domain):
    plan = store.plan
    operation = plan['operation_id']
    evidence = completion_evidence(store)
    case.assertTrue(evidence)
    case.assertEqual(evidence, completion_evidence(store))
    case.assertEqual(evidence['receipt_sha256'], hashlib.sha256((store.archive / 'result.json').read_bytes()).hexdigest())
    source = store.database.read_bytes()
    audio = store.plan['audio']['path']
    from pathlib import Path
    original = Path(audio).read_bytes()
    target = store._locations()[1]
    packet = {p.name: p.read_bytes() for p in target.iterdir()}
    row = dict(id=operation, source=plan['source'], library_id=plan['library_id'])
    ack = NativeAck(domain, row['source'], row['library_id'], operation,
                    completion_key='source-bound:' + hashlib.sha256(plan['track_uuid'].encode()).hexdigest(),
                    completion_digest=store.plan_sha, **evidence)
    path = Path(plan['data_root']) / 'library.json'
    repo = StateRepository(path)
    settings = repo.load().get('settings', {})
    settings['native_analysis_jobs'] = [row]
    repo.save({'settings': settings})
    case.assertEqual(pending_acks(repo), ())
    for folder in (store.archive, store.folder):
        for name in ('before.db', 'after.db', 'before.xml', 'after.xml'):
            case.assertTrue((folder / name).is_file())
    settings = {**settings, 'native_analysis_jobs': [], 'native_analysis_published': {
        **settings.get('native_analysis_published', {}), ack.completion_key: ack.completion_digest}}
    repo.save({'settings': settings}, native_acks=(ack,))
    reopened = StateRepository(path)
    case.assertEqual(reopened.load()['settings']['native_analysis_published'], settings['native_analysis_published'])
    case.assertEqual(pending_acks(reopened), (ack,))
    retire_native_ack(reopened, ack)
    case.assertEqual(pending_acks(reopened), ())
    case.assertFalse(store.folder.exists())
    case.assertFalse(store.archive.exists())
    case.assertEqual(store.database.read_bytes(), source)
    case.assertEqual(Path(audio).read_bytes(), original)
    case.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, packet)

def unreadable_evidence(target):
    """Simulate failed metadata lookup through both following and non-following calls."""
    def fault(stat):
        def inspect(path, *args, **kwargs):
            if path == target:
                raise OSError(5, 'unreadable recovery evidence')
            return stat(path, *args, **kwargs)
        return inspect

    return patch.multiple(os, stat=fault(os.stat), lstat=fault(os.lstat))

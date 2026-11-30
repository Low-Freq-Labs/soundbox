"""Generated TEMP-only CDJ transaction timing; no native/device/source access.

Run from SoundBox: PYTHONPATH=. .venv/bin/python scripts/benchmark_cdj_retirement.py
Opaque generated catalog bytes exercise make_plan/commit, not renderer SQL.
"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import time
from unittest import mock

from soundbox import cdj_transaction as tx
from soundbox.cdj_usb import DATABASE_FILES
from soundbox.operation_control import operation_scope


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def put(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def sample(count):
    with tempfile.TemporaryDirectory(prefix='soundbox-delete-count-benchmark-') as temporary:
        root = Path(temporary).resolve()
        target = root/'USB'; target.mkdir()
        candidate = root/'candidate'; candidate.mkdir()
        rows = {}
        old = {}
        for index, relative in enumerate(DATABASE_FILES):
            raw = f'generated old catalog {index}'.encode()
            old[relative] = raw
            put(target/relative, raw)
            put(candidate/relative, f'generated new catalog {index}'.encode())
            rows[relative] = dict(size=len(raw), sha256=sha(raw), owned=True)
        removed = []
        for index in range(count):
            relative = f'Contents/Group-{index//4:05}/Asset-{index:05}.wav'
            raw = f'generated removed asset {index:05}'.encode()
            put(target/relative, raw)
            rows[relative] = dict(size=len(raw), sha256=sha(raw), owned=True)
            removed.append(relative)
        retained = ['Contents/retained.wav', 'Contents/unowned.wav']
        survivors = {}
        for index, relative in enumerate(retained):
            raw = f'generated survivor {index}'.encode(); put(target/relative, raw)
            rows[relative] = dict(size=len(raw), sha256=sha(raw), owned=index==0)
            info=(target/relative).stat(); survivors[relative]=(raw,info.st_ino,info.st_mtime_ns)
        volume = '00000000-0000-4000-8000-000000000001'
        before = dict(schema=1,volume_uuid=volume,generation='0'*32,db_id=42,
                      selection=[],files=rows,view=dict(tracks=1,playlists=[]))
        put(target/tx.MANIFEST,tx._json(before))
        session=tx.CdjSession(target,[],token=target.stat().st_dev,volume_uuid=volume)
        started=time.perf_counter()
        plan=tx.make_plan(session,candidate,selection=[],db_id=42,view=dict(tracks=1,playlists=[]),
                          retained_files=retained,removed_files=removed,recovery_root=root/'receipts')
        plan_seconds=time.perf_counter()-started
        assert len(plan.changes)==count+3
        counters={}; metrics={}; phases={}; callbacks=[]
        real_guard=tx.CdjSession.guard; real_revalidate=tx.CdjSession.revalidate; real_hash=tx._hash_file
        def guard(owner,path):
            counters['guards']=counters.get('guards',0)+1; return real_guard(owner,path)
        def revalidate(owner):
            counters['revalidations']=counters.get('revalidations',0)+1; return real_revalidate(owner)
        def hash_file(path,*args,**kwargs):
            counters['hashes']=counters.get('hashes',0)+1; return real_hash(path,*args,**kwargs)
        def metric(name,value=1,*,peak=False):
            metrics[name]=max(metrics.get(name,0),value) if peak else metrics.get(name,0)+value
        def phase(name,done,total,label):
            phases[name]=phases.get(name,0)+1
            if name!='CDJ checking' or done in (0,total): callbacks.append(('phase',name,done,total,label))
        def progress(done,total,label):
            callbacks.append(('progress',done,total,label))
        with mock.patch.object(tx.CdjSession,'guard',guard),mock.patch.object(tx.CdjSession,'revalidate',revalidate), \
                mock.patch.object(tx,'_hash_file',hash_file),mock.patch.object(tx,'record_metric',metric),operation_scope(None,phase):
            started=time.perf_counter(); manifest=tx.commit(plan,on_progress=progress); commit_seconds=time.perf_counter()-started
        for relative,expected in survivors.items():
            path=target/relative; info=path.stat()
            assert (path.read_bytes(),info.st_ino,info.st_mtime_ns)==expected
        assert all(not (target/path).exists() for path in removed)
        assert not (target/tx.JOURNAL).exists()
        for relative,raw in old.items():
            assert (target/'.soundbox-cdj/transactions'/manifest['generation']/relative).read_bytes()==raw
            assert (target/relative).read_bytes()==(candidate/relative).read_bytes()
        normalized=dict(manifest);normalized.pop('generation')
        return dict(retired=count,changes=len(plan.changes),plan_seconds=plan_seconds,commit_seconds=commit_seconds,
                    metrics=metrics,counters=counters,phase_counts=phases,callbacks_sha256=sha(tx._json(callbacks)),
                    result_sha256=sha(tx._json(normalized)),source_sha256=sha(Path(tx.__file__).read_bytes()))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assets',type=int,default=2728)
    parser.add_argument('--samples',type=int,default=3)
    args=parser.parse_args()
    if args.assets<1 or args.samples<1:parser.error('assets and samples must be positive')
    results=[sample(args.assets) for _ in range(args.samples)]
    assert len({r['callbacks_sha256'] for r in results})==1
    assert len({r['result_sha256'] for r in results})==1
    assert all(r['counters']==results[0]['counters'] for r in results)
    print(json.dumps(dict(samples=results,median_commit_seconds=statistics.median(r['commit_seconds'] for r in results),
                          median_plan_seconds=statistics.median(r['plan_seconds'] for r in results)),indent=2))


if __name__=='__main__':main()

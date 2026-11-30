"""Pure generated disposal-history matching time; no music, AppData, Qt or devices.

PYTHONPATH=. .venv/bin/python scripts/benchmark_graveyard_disposals.py
Results do not measure complete UI frames, native writes or device throughput.
"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import time
from uuid import UUID

from soundbox import graveyard
from soundbox.library import Library,Track


def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':')).encode()
def sha(value):return hashlib.sha256(encoded(value)).hexdigest()


def fixture(count,foreign,legacy):
    source='/generated/current/master.db';tracks={};records={};facts=[]
    for index in range(count):
        local=str(index+1);uid=str(UUID(int=index+1,version=4));path=f'/generated/music/{local}.wav'
        raw=f'/generated/native-alias/{local}.wav'
        tracks[local]=Track(local,'Generated','',Path(path).as_uri(),source_native_id=local,
                            source_uuid=uid,source_native_path=raw)
        facts.append([local,uid,path,raw])
        record=dict(format=graveyard.DISPOSAL_FORMAT,kind='track-disposal',source=source,
            source_kind='rekordbox-db',library_id='123',local_id=local,native_id=local,uuid=uid,
            path=path,native_path=raw,operation_id='generated-'+local,trash='',kept=True,plan_sha256='a'*64)
        records[graveyard.disposal_key(record)]=record
        for other in range(foreign):
            value={**record,'source':f'/generated/foreign-{other}/master.db','library_id':str(456+other)}
            records[graveyard.disposal_key(value)]=value
    for index in range(legacy):records['legacy-'+str(index)]=dict(path=f'/generated/old/{index}.wav',operation_id='legacy')
    settings={graveyard.DISPOSAL_KEY:records}
    library=Library(tracks,[],source,source_kind='rekordbox-db',source_library_id='123')
    return library,settings,set(tracks),facts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tracks',type=int,default=500)
    parser.add_argument('--foreign-sources',type=int,default=4)
    parser.add_argument('--legacy',type=int,default=500)
    parser.add_argument('--iterations',type=int,default=100)
    parser.add_argument('--samples',type=int,default=5)
    args=parser.parse_args()
    if min(args.tracks,args.iterations,args.samples)<1 or min(args.foreign_sources,args.legacy)<0:
        parser.error('counts/iterations/samples must be positive; foreign/legacy can be zero')
    library,settings,wanted,facts=fixture(args.tracks,args.foreign_sources,args.legacy)
    before=sha([settings,facts]);expected=set(wanted)
    assert graveyard.disposed_ids(library,settings,wanted,verified=True)==expected
    samples=[]
    for _ in range(args.samples):
        started=time.perf_counter()
        for _ in range(args.iterations):
            actual=graveyard.disposed_ids(library,settings,wanted,verified=True)
            assert actual==expected
        samples.append(time.perf_counter()-started)
    assert sha([settings,facts])==before
    report=dict(scope='pure-generated-disposal-history',counts=vars(args),
        receipts=len(settings[graveyard.DISPOSAL_KEY]),input_sha256=before,
        output_sha256=sha(sorted(expected)),input_unchanged=True,
        seconds=samples,median_seconds_per_call=statistics.median(samples)/args.iterations,
        implementation_sha256=hashlib.sha256(Path(graveyard.__file__).read_bytes()).hexdigest())
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()

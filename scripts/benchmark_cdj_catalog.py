"""Pure generated CDJ baseline reconciliation; no Qt, source, devices or renderer.

PYTHONPATH=. .venv/bin/python scripts/benchmark_cdj_catalog.py
Measures Python reconciliation only, not full planning/publication/throughput.
"""
from copy import deepcopy
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import time
from types import SimpleNamespace

from soundbox import cdj_catalog
from soundbox.cdj_usb import DATABASE_FILES


def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':')).encode()
def sha(value):return hashlib.sha256(encoded(value)).hexdigest()


def fixture(count,nodes):
    tracks=[];files={}
    for identity in range(1,count+1):
        track=dict(id=str(identity),source_id=identity,master_db_id=42,
            audio=f'/Contents/{identity}.wav',analysis=f'/PIONEER/USBANLZ/{identity}/ANLZ0000.DAT',
            artwork='',title=f'Generated {identity}',artist='Generated artist',album='Generated album',
            bpm=12000,key='8A',duration=1,info=dict(comments='Generated benchmark',rating='0',year='2026'))
        tracks.append(track)
        for name in (track['audio'],*[track['analysis'][:-3]+ext for ext in ('DAT','EXT','2EX')]):
            files[name.lstrip('/')]=dict(size=1024,sha256='a'*64,owned=True)
    playlists=[]
    for index in range(nodes):
        members=[1+(index*10+offset)%count for offset in range(10)]
        members.append(members[0])
        playlists.append(dict(id=str(index+1),parent='0',title=f'Set {index}',folder=False,
            source_id=index+10000,entries=[[f'Generated {member}',f'/Contents/{member}.wav'] for member in members]))
    view=dict(track_rows=tracks,playlists=playlists,classic_track_rows=deepcopy(tracks),
              classic_playlists=deepcopy(playlists),preferences=dict(colors=['Generated']))
    previous=dict(schema=1,db_id=42,selection=[10000],files=files,track_inputs={str(i):'b'*64 for i in range(1,count+1)},
        playlist_hints={str(i):[i] for i in range(nodes)},view=view,library_managed=True,
        foreign_tracks=[count],next_track_id=count+1,next_playlist_id=nodes+1,extra=dict(values=['owned']))
    catalog=deepcopy(view)
    for key in ('playlists','classic_playlists'):
        for row in catalog[key]:row.pop('source_id')
    for key in ('track_rows','classic_track_rows'):catalog[key][0]['title']='New observed title'
    native=SimpleNamespace(catalog=catalog,files=tuple((path,('generated '+path).encode()) for path in DATABASE_FILES))
    if len(encoded(previous))>8*1024*1024:raise ValueError('fixture exceeds ordinary saved manifest budget')
    return native,previous


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tracks',type=int,default=3300);parser.add_argument('--playlists',type=int,default=660)
    parser.add_argument('--samples',type=int,default=5);parser.add_argument('--iterations',type=int,default=5)
    args=parser.parse_args()
    if min(args.tracks,args.playlists,args.samples,args.iterations)<1:parser.error('all counts must be positive')
    native,previous=fixture(args.tracks,args.playlists)
    before=sha([previous,native.catalog,[(key,raw.hex()) for key,raw in native.files]])
    expected=cdj_catalog.current_baseline(native,previous,42);expected_sha=sha(expected)
    assert '1' not in expected['track_inputs'] and 'Contents/1.wav' not in expected['files']
    assert expected['extra']==previous['extra'] and expected['extra'] is not previous['extra']
    assert len(expected['view']['track_rows'])==args.tracks
    assert all('source_id' in row for row in expected['view']['playlists'])
    times=[]
    for _ in range(args.samples):
        elapsed=0
        for _ in range(args.iterations):
            started=time.perf_counter();result=cdj_catalog.current_baseline(native,previous,42)
            elapsed+=time.perf_counter()-started
            assert sha(result)==expected_sha
        times.append(elapsed)
    assert sha([previous,native.catalog,[(key,raw.hex()) for key,raw in native.files]])==before
    print(json.dumps(dict(scope='pure-generated-cdj-baseline',counts=vars(args),manifest_bytes=len(encoded(previous)),
        input_sha256=before,output_sha256=expected_sha,input_unchanged=True,seconds=times,
        median_seconds_per_call=statistics.median(times)/args.iterations,
        implementation_sha256=hashlib.sha256(Path(cdj_catalog.__file__).read_bytes()).hexdigest()),indent=2))


if __name__=='__main__':main()

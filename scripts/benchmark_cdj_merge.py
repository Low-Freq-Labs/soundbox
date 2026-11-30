"""Time selected deletion of copied offline or generated CDJ catalogs, never a USB.

PYTHONPATH=. .venv/bin/python scripts/benchmark_cdj_merge.py --samples 7
Use --source NEW_TEMP_PATH --generate 10000 2000 to generate catalogs once;
reuse --source for matched runs, then retire the completed generated catalogs.
Reports independent decoded/output witnesses; not physical deletion throughput.
Explicit inputs share release-fixture offline-root admission. Catalog/recipe
capture uses pinned no-follow descriptors; redirects grant no foreign payload reads.
"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import time
import wave

from research.cdj_export.export_compare import classic_semantics,extended_semantics,sql_rows
from scripts.check_fixtures import OfflineReadSession,cdj_reference,offline_path
from soundbox.cdj_usb import DATABASE_FILES,renderer_path,run_renderer

ROOT=Path(__file__).resolve().parents[1]
KEY_SOURCE=ROOT/'native/cdj/vendor/rbxport/crates/rbl-onelibrary/src/key.rs'


def sha(raw):return hashlib.sha256(raw).hexdigest()


def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':')).encode()


def copied_inputs(source):
    """Admit all fixed copied inputs before reading any catalog payload."""
    root=offline_path(source)
    if not root.is_dir():raise ValueError('Expected an offline copied catalog directory')
    paths={}
    for relative in (*DATABASE_FILES,'fixture.json'):
        path=root/relative
        resolved=offline_path(path)
        if resolved!=path or not resolved.is_relative_to(root):
            raise ValueError('Copied CDJ input redirects outside its fixed path: '+relative)
        if relative!='fixture.json' and not resolved.is_file():
            raise ValueError('Copied CDJ catalog is missing or not a regular file: '+relative)
        paths[relative]=resolved
    return root,paths


def capture_inputs(source):
    """Detach one fixed catalog/recipe capture; later path redirects grant no reads."""
    root=offline_path(source)
    reader=OfflineReadSession(root)
    try:
        admitted,paths=copied_inputs(root)
        if admitted!=root:raise ValueError('Copied CDJ input root changed during admission')
        reader.revalidate()
        def stamp(relative):
            try:return reader.stamp(relative)
            except FileNotFoundError:
                if relative!='fixture.json':raise
                return None
        before={relative:stamp(relative) for relative in paths}
        originals={relative:reader.read(relative) for relative in DATABASE_FILES}
        recipe=(reader.read('fixture.json',limit=1024*1024)
                if before['fixture.json'] is not None else None)
        if before!={relative:stamp(relative) for relative in paths}:
            raise ValueError('Copied CDJ inputs changed during capture')
        return root,originals,json.loads(recipe) if recipe is not None else None
    finally:reader.close()


def generate(destination,count,nodes):
    """Keep only three generated catalogs; retire audio/analysis with the TEMP root."""
    destination=destination.resolve()
    if destination.exists() or not destination.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise ValueError('generated catalog destination must be a new path under TEMP')
    with tempfile.TemporaryDirectory(prefix='soundbox-cdj-generated-') as temporary:
        root=Path(temporary).resolve();audio=root/'source.wav'
        with wave.open(str(audio),'wb') as stream:
            stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(44100)
            stream.writeframes(b'\0\0'*44100)
        run_renderer('defaults',root)
        packet=root/'packet.json'
        packet.write_bytes(encoded(dict(audio=str(audio),original_name=audio.name,
            beats=[dict(number=1,tempo=12000,time_ms=0),dict(number=2,tempo=12000,time_ms=500)])))
        run_renderer('saved-analysis',root,packet)
        tracks=[];extras=[]
        for identity in range(1,count+1):
            tracks.append(dict(metadata=dict(track_number=0,disc_number=0,bit_depth=16,play_count=0,
                analysed=41,hot_cue_auto_load=True,date_created='2026-10-28',isrc=''),
                cues=[],device=None,id=identity,source_path=str(audio),title=f'T{identity:05}',
                artist='Generated',album='Benchmark',genre='',label='',key='8A',comment='',
                date_added='2026-10-28',release_date='',bpm_x100=12000,duration_sec=1,rating=0,
                color_id=0,year=0,bitrate=705,sample_rate=44100,file_size=audio.stat().st_size,
                analysis=[],analysis_source=str(root/'packet/ANLZ0000.DAT'),
                source_unavailable=False,artwork=None,my_tags=[]))
            extras.append(dict(source_id=identity,content_link=788224,cue_update_count=0,
                analysis_data_update_count=0,information_update_count=0,
                legacy_analysis_date='2026-10-28',legacy_kuvo_public=False))
        playlists=[dict(device_id=101,id=1001,name='Delete',parent_id=0,folder=False,track_indices=[0,1,2,2]),
                   dict(device_id=102,id=1002,name='Keep folder',parent_id=0,folder=True,track_indices=[]),
                   dict(device_id=103,id=1003,name='Keep empty',parent_id=0,folder=True,track_indices=[])]
        for index in range(nodes-1):
            members=[2+(index*10+offset)%(count-2) for offset in range(10)]
            playlists.append(dict(device_id=104+index,id=1004+index,name=f'Keep {index:05}',
                parent_id=1002,folder=False,track_indices=members+[members[0]]))
        request=dict(native_profile='rekordbox-6.8.7.0303',tracks=tracks,track_extras=extras,
            playlists=playlists,my_tags=[],settings_database=str(root/'settings.db'),settings_pdb=None,
            settings_files=[],db_id=42,tag_master_db_id=42,classic_background=0)
        path=root/'render.json';path.write_bytes(encoded(request));seed=root/'seed'
        result=run_renderer('render',root,path,seed)
        assert result['tracks']==count and result['view']['tracks']==count
        assert len(result['view']['playlists'])==nodes+2
        # TEMP names are incidental inputs; retain a normalized recipe witness.
        normalized=path.read_bytes().replace(str(root).encode(),b'<GENERATED-TEMP>')
        receipt=dict(format='soundbox-generated-cdj-benchmark-v1',tracks=count,playlists=nodes+2,
            request_sha256=sha(normalized),generator_sha256=sha(Path(__file__).read_bytes()),
            audio_sha256=sha(audio.read_bytes()),
            catalogs={relative:sha((seed/relative).read_bytes()) for relative in DATABASE_FILES})
        destination.mkdir()
        for relative in DATABASE_FILES:
            output=destination/relative;output.parent.mkdir(parents=True,exist_ok=True)
            output.write_bytes((seed/relative).read_bytes())
        (destination/'fixture.json').write_bytes(encoded(receipt))


def sample(source):
    source,originals,fixture=capture_inputs(source)
    with tempfile.TemporaryDirectory(prefix='soundbox-cdj-merge-benchmark-') as temporary:
        root=Path(temporary).resolve();baseline=root/'baseline';candidate=root/'candidate'
        for relative,raw in originals.items():
            path=baseline/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        before=run_renderer('inspect',baseline)
        selected=next(int(row['id']) for row in before['playlists'] if not row['folder'])
        classic_entries=classic_semantics(originals[DATABASE_FILES[0]])['8']
        classic_selected={row['track_id'] for row in classic_entries if row['playlist_id']==selected}
        plus_selected={int(identity) for identity in before['playlist_track_ids'].get(str(selected),[])}
        retained_paths={entry[1] for key in ('playlists','classic_playlists') for row in before[key]
                        if int(row['id'])!=selected for entry in row['entries']}
        request=dict(baseline=str(baseline),partial=None,output=str(candidate),playlists=[],track_ids=[],
                     artwork={},my_tags=[],preserve_playlists=[],selected_only=True,
                     selected_track_ids=[],selected_playlist_ids=[selected])
        path=root/'delete.json';path.write_bytes(encoded(request))
        started=time.perf_counter();after=run_renderer('merge',root,path);elapsed=time.perf_counter()-started
        for key in ('playlists','classic_playlists'):
            old={int(row['id']):row for row in before[key]}
            new={int(row['id']):row for row in after[key]}
            assert selected in old and selected not in new
            for identity,row in old.items():
                if identity!=selected:assert new[identity]==row
        for tracks_key,candidates in (('track_rows',plus_selected),('classic_track_rows',classic_selected)):
            rows={int(row['id']):row for row in before[tracks_key]}
            remaining={int(row['id']):row for row in after[tracks_key]}
            retired={identity for identity,row in rows.items() if identity in candidates and row['audio'] not in retained_paths}
            assert remaining=={identity:row for identity,row in rows.items() if identity not in retired}
        if fixture is not None:
            assert fixture['format']=='soundbox-generated-cdj-benchmark-v1'
            assert {key:sha(raw) for key,raw in originals.items()}==fixture['catalogs']
            assert before['tracks']==fixture['tracks'] and after['tracks']==before['tracks']-2
            assert selected==101 and next(row['title'] for row in before['playlists'] if row['id']=='101')=='Delete'
            for key in ('track_rows','classic_track_rows'):
                assert {row['source_id'] for row in before[key]}-{row['source_id'] for row in after[key]}=={1,2}
                assert 3 in {row['source_id'] for row in after[key]}
        assert all((baseline/relative).read_bytes()==raw for relative,raw in originals.items())
        independent=dict(classic=classic_semantics((candidate/DATABASE_FILES[0]).read_bytes()),
                         extended=extended_semantics((candidate/DATABASE_FILES[1]).read_bytes()),
                         plus=sql_rows(candidate/DATABASE_FILES[2],KEY_SOURCE))
        return dict(seconds=elapsed,input_sha256={key:sha(raw) for key,raw in originals.items()},
                    decoded_sha256=sha(encoded(independent)),view_sha256=sha(encoded(after)),
                    classic_sha256=sha((candidate/DATABASE_FILES[0]).read_bytes()),
                    extended_sha256=sha((candidate/DATABASE_FILES[1]).read_bytes()),
                    before_tracks=before['tracks'],after_tracks=after['tracks'],selected_playlist=selected)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--samples',type=int,default=7)
    parser.add_argument('--source',type=Path,help='explicit copied/generated catalog root; default required offline fixture')
    parser.add_argument('--generate',nargs=2,type=int,metavar=('TRACKS','PLAYLISTS'),
                        help='create --source as new TEMP-only generated catalogs before timing')
    args=parser.parse_args()
    if args.samples<1:parser.error('samples must be positive')
    if args.generate:
        count,nodes=args.generate
        if args.source is None or not 3<=count<=10000 or not 2<=nodes<=2000:
            parser.error('generate needs --source,3..10000 tracks and2..2000 playlists')
        generate(args.source,count,nodes)
    source,_originals,fixture=capture_inputs(args.source if args.source else cdj_reference()/'native')
    del _originals
    results=[sample(source) for _ in range(args.samples)]
    for key in results[0]:
        if key!='seconds':assert all(row[key]==results[0][key] for row in results)
    print(json.dumps(dict(samples=results,median_seconds=statistics.median(r['seconds'] for r in results),
                          renderer_sha256=sha(renderer_path().read_bytes()),
                          benchmark_sha256=sha(Path(__file__).read_bytes()),
                          fixture=fixture,
                          merge_source_sha256=sha((ROOT/'native/cdj/src/merge.rs').read_bytes())),indent=2))


if __name__=='__main__':main()

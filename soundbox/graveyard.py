"""Read-only Graveyard identities and bounded filesystem accounting.

Historical rows are display/review evidence, never active Collection tracks or
native edit authority. All native SQL reads use a private stable snapshot.
"""
from copy import deepcopy
from pathlib import Path
import stat
import tempfile
import hashlib

from .analysis import identity
from .rekordbox_db import _camelot, _copy_stable_snapshot
from .rekordbox_write import _connect, _identity, _rows, _digest, _cell
from . import graveyard_legacy,graveyard_history


RECOVERED_FORMAT=graveyard_history.FORMAT
DISPOSAL_KEY='graveyard_disposals'
DISPOSAL_FORMAT='soundbox-graveyard-disposal-v1'
PRESENTATION_KEY='graveyard_presentation'
_PRESENTATION_FORMAT='soundbox-graveyard-presentation-v1'


def _presentation_dependencies(library,settings,imported):
    from . import source_truth,shared_imports
    if not isinstance(imported,dict):raise ValueError('Current imported identity is unavailable')
    return _digest(dict(scope=source_truth.scope(library),history=settings.get(DISPOSAL_KEY,{}),
        bindings=settings.get(shared_imports.BINDINGS,[]),
        imported={key:row.get('path') if isinstance(row,dict) else None for key,row in imported.items()},
        tracks=[(key,t.track_id,t.native_id,t.source_uuid,str(t.path),t.source_native_path,t.imported)
                for key,t in sorted(library.tracks_by_id.items())],issues=library.source_binding_issues))


def prepare_presentation(observed,cached,settings,track_ids,*,imported):
    """Prepare the accepted saved view after an independently fresh source read.

    The caller owns that read and canonical publication. Cached identities must
    produce exactly the same history view; this receipt never verifies a source
    or authorizes Restore/Delete/native work. It only preserves instant paint.
    """
    from . import source_truth
    scope=source_truth.scope(observed)
    if scope!=source_truth.scope(cached):raise ValueError('Presentation sources differ')
    accepted=disposed_ids(observed,settings,track_ids,verified=True,imported=imported)
    if accepted!=disposed_ids(cached,settings,track_ids,verified=True,imported=imported):
        raise ValueError('Cached history differs from the fresh source view')
    record=dict(format=_PRESENTATION_FORMAT,scope=scope,
        dependencies_sha256=_presentation_dependencies(cached,settings,imported),suppressed=sorted(accepted))
    return {**record,'proof_sha256':_digest(record)}


def prepare_cached_presentation(observed,payload,settings,track_ids,*,imported):
    """Bind a fresh accepted view to the prepared snapshot's cold-start model.

    The caller supplies the independently verified observation and owns paired
    canonical publication. Decode, binding projection and saved-import injection
    perform no source/file inspection and confer no verification themselves.
    """
    from . import imports,libcache,shared_imports
    if not isinstance(imported,dict):raise ValueError('Current imported identity is unavailable')
    cached=libcache.decode(payload)
    if cached is None:raise ValueError('Prepared library snapshot is unavailable')
    cached=shared_imports.project(cached,settings.get(shared_imports.BINDINGS,[]),unavailable={})
    imports.inject(cached,imported,repair_missing=False)
    return prepare_presentation(observed,cached,settings,track_ids,imported=imported)


def _presentation_ids(library,settings,imported):
    """An exact saved presentation is not a fresh native-absence observation."""
    from . import source_truth
    record=settings.get(PRESENTATION_KEY)
    try:
        if (not isinstance(record,dict) or set(record)!={'format','scope','dependencies_sha256','suppressed','proof_sha256'}
                or record['format']!=_PRESENTATION_FORMAT or record['scope']!=source_truth.scope(library)
                or not isinstance(record['suppressed'],list)
                or any(type(local) is not str or not local for local in record['suppressed'])
                or record['suppressed']!=sorted(set(record['suppressed']))
                or record['proof_sha256']!=_digest({k:v for k,v in record.items() if k!='proof_sha256'})
                or record['dependencies_sha256']!=_presentation_dependencies(library,settings,imported)):
            return None
    except (ValueError,TypeError,KeyError):return None
    return set(record['suppressed'])


def presentation_matches(observed,settings,track_ids,*,imported):
    """Retain a saved view only against a caller-owned fresh complete readback.

    Curation pins affect absence matching independently of the receipt digest.
    Recompute suppression too, including previously suppressed identities, so
    unchanged track identities alone never preserve an obsolete absence claim.
    """
    saved=_presentation_ids(observed,settings,imported)
    return (saved is not None and saved==disposed_ids(observed,settings,set(track_ids)|saved,
                                                     verified=True,imported=imported))


def _disposal_record(record):
    common={'format','kind','source','source_kind','library_id','local_id','native_id'}
    if (not isinstance(record,dict) or not common<=set(record) or record['format']!=DISPOSAL_FORMAT
            or record['source_kind']!='rekordbox-db'
            or any(type(record[key]) is not str or not record[key] or '\0' in record[key]
                   for key in common-{'format','kind'})
            or not Path(record['source']).is_absolute()):raise ValueError('Invalid scoped disposal identity')
    if record['kind']=='track-disposal':
        fields={'uuid','path','native_path','operation_id','trash','kept','plan_sha256'}
        if (set(record)!=common|fields or type(record['kept']) is not bool
                or any(type(record[key]) is not str or '\0' in record[key] for key in fields-{'kept'})
                or not Path(record['path']).is_absolute() or not Path(record['native_path']).is_absolute()
                or not record['operation_id'] or len(record['plan_sha256'])!=64
                or any(c not in '0123456789abcdef' for c in record['plan_sha256'])):
            raise ValueError('Incomplete disposal path/receipt identity')
    elif record['kind']=='unresolved-entry-dismissal':
        if set(record)!=common|{'proof'} or not _absence_proof(record['proof']):
            raise ValueError('Invalid scoped native-absence receipt')
    else:raise ValueError('Unknown scoped disposal kind')
    return record


def _absence_proof(proof):
    return (isinstance(proof,dict) and set(proof)=={'kind','database_sha256'}
        and proof['kind']=='native-absent-snapshot' and type(proof['database_sha256']) is str
        and len(proof['database_sha256'])==64 and all(c in '0123456789abcdef' for c in proof['database_sha256']))


def disposal_key(record):
    return 'source-bound:'+_digest(_disposal_record(record))


def remember_disposal(existing,record):
    """Append exact compact receipts without attributing or replacing legacy rows."""
    if not isinstance(existing,dict):raise ValueError('Saved disposal history needs reconciliation')
    key=disposal_key(record)
    if key in existing and existing[key]!=record:raise ValueError('Saved disposal receipt changed')
    return {**existing,key:deepcopy(record)}


def disposed_ids(library,settings,track_ids,*,verified=False,imported=None):
    """Read-only history matching; no audio resolution or source authority.

    Native aliases retain distinct raw/canonical facts. Ordinary absent-row
    receipts need current-scope curation pins; explicit legacy adoption has its
    separate verified-absence proof. Unadopted legacy receipts remain history
    and cannot veto a known source's unrelated logical ID.
    """
    from . import source_truth
    if library is None or library.source_kind!='rekordbox-db':return set()
    try:scope=source_truth.scope(library)
    except (ValueError,TypeError):return set()
    records=settings.get(DISPOSAL_KEY,{})
    if not isinstance(records,dict):return set()
    wanted=set(track_ids)
    if not wanted:return set()
    if not verified:
        prepared=_presentation_ids(library,settings,imported)
        if prepared is not None:return wanted&prepared
    result=set();native_ids=None;legacy_identities=None;legacy_issues=None
    current_scope=(scope['source'],scope['kind'],scope['library_id'])
    header=settings.get(source_truth.CURATION,{})
    active=(header.get('active',{}) if isinstance(header,dict) and header.get('format')==source_truth._FORMAT else {})
    pins=(active.get('pins',{}) if isinstance(active,dict) and active.get('scope')==scope else {})
    if not isinstance(pins,dict):pins={}
    for key,record in records.items():
        if not isinstance(record,dict):continue
        if record.get('format')==graveyard_legacy.FORMAT:
            if (record.get('source'),record.get('source_kind'),record.get('library_id'))!=current_scope:continue
            local=record.get('local_id')
            if type(local) is not str or local not in wanted:continue
            if legacy_identities is None:
                legacy_identities=({t.native_id for t in library.tracks_by_id.values()},
                                   {t.source_uuid for t in library.tracks_by_id.values() if t.source_uuid})
                legacy_issues=graveyard_legacy.issue_bindings(library,settings)
            if graveyard_legacy.matches(record,key,records,library,verified=verified,
                                        identities=legacy_identities,issues=legacy_issues,imported=imported):
                result.add(local)
            continue
        if record.get('format')==DISPOSAL_FORMAT:
            # Foreign/unrequested rows grant no suppression and need no hash
            # proof. Fully verify every remaining current candidate freshly.
            if (record.get('source'),record.get('source_kind'),record.get('library_id'))!=current_scope:continue
            local=record.get('local_id')
            if type(local) is not str or local not in wanted:continue
            try:
                if key!=disposal_key(record):continue
            except (ValueError,TypeError,KeyError):continue
        elif ('format' not in record and record.get('kind')=='unresolved-entry-dismissal'
                and (record.get('source'),record.get('library_id'))==(scope['source'],scope['library_id'])
                and isinstance(record.get('native_id'),str) and record['native_id'] and _absence_proof(record.get('proof'))):
            # This older receipt already captured its native source/absence;
            # its map key supplies the historical logical ID, not a new scope.
            local=key
        else:continue
        if local not in wanted:continue
        current=library.tracks_by_id.get(local)
        if local in library.source_binding_issues:
            # A removed registered import keeps its binding and private curation.
            # Explain only that exact unavailable alias: a retained pre-write pin,
            # fresh complete absence, unique binding and unchanged saved import.
            if not verified or current is not None or record['kind']!='track-disposal':continue
            pin=pins.get(local)
            if (not isinstance(pin,dict) or (pin.get('native_id'),pin.get('uuid'),pin.get('path'))
                    !=(record['native_id'],record['uuid'],record['native_path'])):continue
            if legacy_identities is None:
                legacy_identities=({track.native_id for track in library.tracks_by_id.values()},
                                   {track.source_uuid for track in library.tracks_by_id.values() if track.source_uuid})
                legacy_issues=graveyard_legacy.issue_bindings(library,settings)
            if (record['native_id'] not in legacy_identities[0] and record['uuid'] not in legacy_identities[1]
                    and graveyard_legacy.explained_issues(record,library,legacy_issues,imported)):
                result.add(local)
            continue
        if record['kind']=='unresolved-entry-dismissal':
            if not verified or current is not None:continue
            if native_ids is None:native_ids={track.native_id for track in library.tracks_by_id.values()}
            if record['native_id'] not in native_ids:result.add(local)
            continue
        raw=record['native_path']
        if current is not None:
            if (record['uuid'] and current.imported
                    or not record['uuid'] and (not current.imported or record['native_id']!=local)):continue
            if ((current.native_id,current.source_uuid)!=(record['native_id'],record['uuid'])
                    or (current.source_native_path or str(current.path))!=raw):continue
            # A reader exposing a separate raw alias has independent canonical
            # facts too; both must still match. A raw-only reader matches the
            # exact captured native spelling without resolving it on the GUI.
            if current.source_native_path and str(current.path)!=record['path']:continue
            result.add(local)
        else:
            pin=pins.get(local)
            if (isinstance(pin,dict) and (pin.get('native_id'),pin.get('uuid'),pin.get('path'))
                    ==(record['native_id'],record['uuid'],raw)):
                result.add(local)
    return result


def archive_path(root,source,library_id):
    return Path(root)/graveyard_history.DIRECTORY/graveyard_history.filename(source,library_id)


def _display(row, artists, albums, genres, keys):
    path=Path(row['FolderPath'])
    return dict(id=row['ID'],title=row.get('Title') or path.stem,
        artist=artists.get(str(row.get('ArtistID')),''),album=albums.get(str(row.get('AlbumID')),''),
        genre=genres.get(str(row.get('GenreID')),''),bpm=f"{row['BPM']/100:.2f}" if row.get('BPM') else '',
        key=_camelot(keys.get(str(row.get('KeyID')),'')),time=_duration(int(row.get('Length') or 0)),
        format=path.suffix.lstrip('.').upper(),size=int(row.get('FileSize') or 0),
        location=str(path),sampleRate=str(row.get('SampleRate') or ''),bitDepth=str(row.get('BitDepth') or ''),
        bitrate=str(row.get('BitRate') or ''),rating=str(row.get('Rating') or 0),year=str(row.get('ReleaseYear') or 0),
        comments=row.get('Commnt') or '',playCount=str(row.get('DJPlayCount') or 0),dateCreated=row.get('DateCreated') or '')


def _duration(seconds):
    minutes,seconds=divmod(max(0,seconds),60);hours,minutes=divmod(minutes,60)
    return f'{hours}:{minutes:02}:{seconds:02}' if hours else f'{minutes}:{seconds:02}'


def catalog(source,library_id,track_ids,*,imported=None,bindings=(),remembered=None,should_cancel=lambda:False):
    """One metadata snapshot and stat per distinct path; no audio hydration/read."""
    source=Path(source) if source else None;imported=imported or {};remembered=remembered or {}
    lookup={str(tid):str(tid) for tid in track_ids}
    bound_uuids={};conflicts=set()
    for binding in bindings:
        if binding.get('source')==str(source) and binding.get('library_id')==library_id and binding.get('local_id') in lookup:
            tid=binding['local_id']
            if tid in bound_uuids:conflicts.add(tid)
            bound_uuids[tid]=binding.get('native_uuid');lookup[tid]=binding['native_id']
    rows: dict[str,dict]={};capture_sha=''
    artists: dict[str,str]={};albums: dict[str,str]={};genres: dict[str,str]={};keys: dict[str,str]={}
    native_paths: dict[str,list[dict]]={}
    if source is not None:
        with tempfile.TemporaryDirectory(prefix='soundbox-graveyard-read-') as folder:
            local=Path(folder).resolve()/'master.db';_copy_stable_snapshot(source,local)
            with local.open('rb') as stream:capture_sha=hashlib.file_digest(stream,'sha256').hexdigest()
            if should_cancel():raise RuntimeError('Graveyard scan cancelled')
            conn=_connect(local,readonly=True)
            try:
                if _identity(conn)!=(library_id,'6000'):raise ValueError('Graveyard source library changed')
                rows={str(r['ID']):r for r in _rows(conn,'djmdContent')}
                for table,dest,field in (('djmdArtist',artists,'Name'),('djmdAlbum',albums,'Name'),
                                         ('djmdGenre',genres,'Name'),('djmdKey',keys,'ScaleName')):
                    dest.update({str(r['ID']):r[field] or '' for r in _rows(conn,table)})
            finally:conn.close()
        # Native aliases only need path resolution, never payload access.
        for row in rows.values():
            if should_cancel():raise RuntimeError('Graveyard scan cancelled')
            if not row.get('rb_local_deleted') and row.get('FolderPath'):
                try:path=str(Path(row['FolderPath']).resolve(strict=True))
                except (OSError,RuntimeError):continue
                native_paths.setdefault(path,[]).append(dict(id=row['ID'],uuid=row['UUID'],title=row['Title']))
    entries: dict[str,dict]={};observed={}
    for tid,native_id in lookup.items():
        if should_cancel():raise RuntimeError('Graveyard scan cancelled')
        current=rows.get(native_id);history=remembered.get(tid);record=imported.get(tid)
        if (tid in conflicts or current and (tid in bound_uuids and current['UUID']!=bound_uuids[tid]
                or history and current['UUID']!=history.get('uuid'))):
            entries[tid]=dict(id=tid,error='Native identity changed; historical data retained',path='',native_id=native_id);continue
        if current:
            raw_path=current.get('FolderPath') or '';display=_display(current,artists,albums,genres,keys)
            native=dict(id=native_id,uuid=current['UUID'],active=not bool(current['rb_local_deleted']))
        elif record:
            raw_path=record['path'];p=Path(raw_path)
            display=dict(id=tid,title=p.stem,location=raw_path,time=_duration(int(record.get('time') or 0)),
                         format=p.suffix.lstrip('.').upper(),size=record.get('size',0),artist='')
            native=dict(id=native_id,uuid='',active=False)
        elif history and history.get('id')==native_id and history.get('library_id')==library_id and history.get('source')==str(source):
            raw_path=history['path'];display=deepcopy(history['display']);native=dict(id=native_id,uuid=history['uuid'],active=False)
        else:
            entries[tid]=dict(id=tid,native_id=native_id,path='',error='No verified file path is available',
                native_absent=source is not None and native_id not in rows,
                proof=dict(kind='native-absent-snapshot',database_sha256=capture_sha) if source is not None else {})
            continue
        entry=dict(id=tid,native_id=native_id,native=native,path=raw_path,display=display,error='',exists=False)
        if current:
            entry['proof']=dict(kind='native-read-snapshot',database_sha256=capture_sha,
                                row_sha256=_digest({k:_cell(v) for k,v in current.items()}))
        elif history:entry['proof']=deepcopy(history.get('proof',{}))
        try:
            p=Path(raw_path)
            if not raw_path or not p.is_absolute():raise ValueError('Native file path is unavailable')
            canonical=p.resolve(strict=True)
            if canonical not in observed:
                s=canonical.stat()
                if not stat.S_ISREG(s.st_mode):raise ValueError('Track path is not a regular file')
                observed[canonical]=dict(canonical=str(canonical),epoch=identity(s),size=s.st_size,
                    allocated=getattr(s,'st_blocks',0)*512,links=s.st_nlink,
                    dataless=bool(getattr(s,'st_flags',0)&getattr(stat,'SF_DATALESS',0x40000000)))
            entry.update(deepcopy(observed[canonical]),exists=True)
            entry['references']=deepcopy(native_paths.get(str(canonical),[]))
        except FileNotFoundError as exc:
            # Prepare the lexical/canonical distinction on this read worker,
            # including absent leaves. Gesture-time approval never resolves it.
            try:entry['canonical']=str(p.resolve(strict=False))
            except (OSError,RuntimeError):pass
            entry['error']=str(exc)
        except (OSError,RuntimeError,ValueError) as exc:entry['error']=str(exc)
        entries[tid]=entry
    return entries


def totals(entries,track_ids=None):
    values=entries.values() if track_ids is None else (entries.get(tid,dict(path='',error='Unknown track')) for tid in set(track_ids))
    seen=set();size=allocated=files=unresolved=unavailable=0
    for entry in values:
        if not entry.get('path'):unresolved+=1;continue
        if not entry.get('exists'):unavailable+=1;continue
        epoch=entry['epoch'];inode=tuple(epoch[:2])
        if inode in seen:continue
        seen.add(inode);files+=1;size+=entry['size'];allocated+=entry['allocated']
    return dict(files=files,size=size,allocated=allocated,unresolved=unresolved,unavailable=unavailable)

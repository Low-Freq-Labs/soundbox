"""Portable historical song identities; no source/media access or write authority."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import stat

FORMAT='soundbox-graveyard-identities-v1'
DIRECTORY='graveyard-identities'
MAX_BYTES=4*1024*1024
MAX_TOTAL_BYTES=64*1024*1024
MAX_FILES=100000


def _text(value,*,empty=False):
    return type(value) is str and '\0' not in value and len(value)<=8192 and (empty or bool(value))


def filename(source,library_id):
    return hashlib.sha256((str(source)+'\0'+str(library_id)).encode()).hexdigest()+'.json'


def _proof(value):
    if not isinstance(value,dict):return False
    if not value:return True  # Legacy absence is retained, never upgraded to proof.
    kind=value.get('kind')
    if type(kind) is not str:return False
    fields={'native-read-snapshot':{'kind','database_sha256','row_sha256'},
        'native-absent-snapshot':{'kind','database_sha256'},
        'native-only-removal-plan':{'kind','operation_id'},
        'retained-exact-native-row':{'kind','provenance','row_sha256'}}.get(kind)
    if fields is None or set(value)!=fields:return False
    for key,item in value.items():
        if not _text(item):return False
        if key.endswith('_sha256') and (len(item)!=64 or any(c not in '0123456789abcdef' for c in item)):return False
    # Historical retention used a lexical receipt path instead of a whole-DB
    # digest. Preserve that closed shape without opening a retired diagnostic
    # path or upgrading it to current native/absence/write authority.
    if kind=='retained-exact-native-row' and not Path(value['provenance']).is_absolute():return False
    return True


def validate(document,*,name=None):
    if (not isinstance(document,dict) or set(document)!={'format','source','library_id','tracks'}
            or document['format']!=FORMAT or not _text(document['source'])
            or not Path(document['source']).is_absolute() or not _text(document['library_id'])
            or not isinstance(document['tracks'],dict)
            or name is not None and name!=filename(document['source'],document['library_id'])):
        raise ValueError('Historical identity archive has an invalid source scope or filename')
    required={'id','uuid','path','source','library_id','display'}
    for local,row in document['tracks'].items():
        if (not _text(local) or not isinstance(row,dict) or not required<=set(row)<=required|{'proof'}
                or not all(_text(row[key]) for key in ('id','uuid','path','source','library_id'))
                or (row['source'],row['library_id'])!=(document['source'],document['library_id'])
                or not Path(row['path']).is_absolute() or not isinstance(row['display'],dict)
                or not _text(row['display'].get('title'),empty=True)
                or any(not _text(key) or not (type(value) in (str,int,bool,type(None))
                    or type(value) is float and math.isfinite(value))
                    or type(value) is str and '\0' in value for key,value in row['display'].items())
                or 'proof' in row and not _proof(row['proof'])):
            raise ValueError('Historical song identity or display/proof is invalid')
    return document


def encode(document,*,name=None):
    validate(document,name=name)
    payload=json.dumps(document,allow_nan=False).encode()
    if len(payload)>MAX_BYTES:raise ValueError('Historical identity archive exceeds its 4 MiB bound')
    return payload


def _object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Historical identity archive contains duplicate keys')
        result[key]=value
    return result


def read(path):
    """Read one bounded regular file, retaining its lexical source identity."""
    path=Path(path)
    if len(path.name)!=69 or not path.name.endswith('.json') or any(c not in '0123456789abcdef' for c in path.name[:-5]):
        raise ValueError('Historical identity archive has an invalid scope filename')
    def identity(info):
        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_BYTES:
            raise ValueError('Historical identity archive is not a bounded regular file')
        return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns
    before=identity(path.lstat())
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(descriptor,'rb') as stream:
        opened=identity(os.fstat(stream.fileno()));raw=stream.read(MAX_BYTES+1)
        closed=identity(os.fstat(stream.fileno()))
    if len(raw)>MAX_BYTES or before!=opened or before!=closed or before!=identity(path.lstat()):
        raise ValueError('Historical identity archive changed during capture')
    document=json.loads(raw,object_pairs_hook=_object)
    validate(document,name=path.name)
    return raw,document


def directory(root):
    """Only flat, scope-named JSON histories belong to this portable namespace."""
    root=Path(root)
    try:info=root.lstat()
    except FileNotFoundError:return {}
    if not stat.S_ISDIR(info.st_mode):raise ValueError('Historical identity directory redirects or is invalid')
    paths:list[Path]=[];expected=0
    with os.scandir(root) as entries:
        for entry in entries:
            if len(paths)>=MAX_FILES:raise ValueError('Too many historical identity archives')
            current=entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(current.st_mode) or current.st_size>MAX_BYTES:
                raise ValueError('Historical identity archive is not a bounded regular file')
            expected+=current.st_size
            if expected>MAX_TOTAL_BYTES:raise ValueError('Historical identity snapshot exceeds its 64 MiB bound')
            paths.append(Path(entry.path))
    result:dict[str,tuple[bytes,dict]]={};size=0
    for path in sorted(paths):
        raw,document=read(path);size+=len(raw)
        if size>MAX_TOTAL_BYTES:raise ValueError('Historical identity snapshot exceeds its 64 MiB bound')
        result[path.name]=raw,document
    return result


def merge(current,incoming):
    """No timestamp grants permission to replace an unequal historical record."""
    validate(current);validate(incoming)
    if (current['source'],current['library_id'])!=(incoming['source'],incoming['library_id']):
        raise ValueError('Historical identity scopes differ')
    rows=dict(current['tracks'])
    for local,row in incoming['tracks'].items():
        if local in rows:
            # Missing and empty legacy proof both mean no proof. Coalescing
            # retains the current representation rather than fabricating one.
            left=dict(rows[local]);right=dict(row)
            if not left.get('proof'):left.pop('proof',None)
            if not right.get('proof'):right.pop('proof',None)
            if json.dumps(left,sort_keys=True,allow_nan=False)!=json.dumps(right,sort_keys=True,allow_nan=False):
                raise ValueError('Historical song records conflict; both current history and backup are preserved')
            continue
        rows[local]=row
    result={**current,'tracks':rows};encode(result)
    return result

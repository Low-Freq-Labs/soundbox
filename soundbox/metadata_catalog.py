"""Bounded read-only Key/Color facts and exact selected catalog identities.

Names, musical aliases and captions are presentation. A selection retains the
actual complete native row; these facts never grant catalog mutation authority.
"""
from copy import deepcopy
import math
import json


MAX_ROWS = 256
TABLES = {'key': 'djmdKey', 'color': 'djmdColor'}
COLOR_NAMES = ('None','Pink','Red','Orange','Yellow','Green','Aqua','Blue','Purple')
_CAMELOT = {
    'C':'8B','Db':'3B','C#':'3B','D':'10B','Eb':'5B','D#':'5B','E':'12B','F':'7B',
    'Gb':'2B','F#':'2B','G':'9B','Ab':'4B','G#':'4B','A':'11B','Bb':'6B','A#':'6B','B':'1B',
    'Cm':'5A','Dbm':'12A','C#m':'12A','Dm':'7A','Ebm':'2A','D#m':'2A','Em':'9A','Fm':'4A',
    'Gbm':'11A','F#m':'11A','Gm':'6A','Abm':'1A','G#m':'1A','Am':'8A','Bbm':'3A','A#m':'3A','Bm':'10A',
}


def camelot(scale):
    return _CAMELOT.get((scale or '').strip(), scale or '')


def validate(catalogs):
    from .rekordbox_write import WriteProofError
    if type(catalogs) is not dict or set(catalogs) - set(TABLES):
        raise WriteProofError('Unknown native metadata catalog facts')
    for rows in catalogs.values():
        if type(rows) is not list or len(rows) > MAX_ROWS:
            raise WriteProofError('Native metadata catalog exceeds its bounded observation')
        for row in rows:
            if (type(row) is not dict or not row or len(row) > 64
                    or any(type(key) is not str or not key or len(key) > 64
                           or value is not None and type(value) not in (str,int,float)
                           or type(value) is str and (len(value) > 4096 or '\0' in value)
                           or type(value) is float and not math.isfinite(value) for key,value in row.items())):
                raise WriteProofError('Malformed native metadata catalog observation')
    if len(json.dumps(catalogs,ensure_ascii=False,allow_nan=False).encode('utf-8')) > 256*1024:
        raise WriteProofError('Native metadata catalog facts exceed the bounded transport budget')
    return catalogs


def selected(catalogs, field, expected, value):
    from .rekordbox_write import WriteProofError
    validate(catalogs)
    if field not in TABLES or field not in catalogs:
        raise WriteProofError('Refresh the native catalog before changing this selection')
    # Native None/empty/zero are not interchangeable identities. The value
    # codec/protocol validates the allowed zero sentinel independently.
    if type(expected) is not str or type(value) is not str:
        raise WriteProofError('Native catalog selection requires exact raw ID strings')
    ids = sorted({expected,value} - {'0'})
    rows = [row for row in catalogs[field] if row.get('ID') in ids]
    if (len(rows) != len(ids) or any(type(row.get('ID')) is not str for row in rows)
            or sorted(row['ID'] for row in rows) != ids
            or any(type(row.get('rb_local_deleted')) is not int or row['rb_local_deleted'] != 0 for row in rows)):
        raise WriteProofError('The selected native catalog identity is missing, inactive or ambiguous')
    return deepcopy(sorted(rows,key=lambda row:row['ID']))


def label(field, row, *, choice=False):
    from .rekordbox_write import WriteProofError
    if field == 'key':
        scale = row.get('ScaleName')
        if type(scale) is not str or not scale:
            raise WriteProofError('The selected native Key name is unavailable')
        display = camelot(scale)
        return f'{display} ({scale})' if choice and display != scale else display
    if field == 'color':
        caption = row.get('Commnt')
        if caption in (None,'') and row.get('ID') in tuple(str(i) for i in range(len(COLOR_NAMES))):
            return COLOR_NAMES[int(row['ID'])]
        if type(caption) is not str or not caption:
            raise WriteProofError('The selected native Color caption is unavailable')
        return caption
    raise WriteProofError('Unknown native metadata catalog display')


def choices(catalogs, field):
    from .rekordbox_write import WriteProofError
    validate(catalogs)
    if field not in TABLES:
        raise WriteProofError('Unknown native metadata catalog selection')
    rows = catalogs.get(field, [])
    result = []
    seen = set()
    for row in rows:
        identity = row.get('ID')
        if (type(identity) is not str or not identity.isascii() or not identity.isdecimal()
                or not 0 < int(identity) < 2**32 or str(int(identity)) != identity
                or type(row.get('rb_local_deleted')) is not int or row['rb_local_deleted'] != 0):
            continue
        if identity in seen:
            raise WriteProofError('Ambiguous native metadata catalog identity')
        seen.add(identity)
        try:display = label(field,row,choice=True)
        except WriteProofError:continue
        # Keep aliases as distinct choices even when their musical display is
        # equivalent. Their actual ID and complete raw row remain the identity.
        result.append((identity,display))
    return result


def same_rows(left, right):
    from .rekordbox_write import _digest
    return _digest(left) == _digest(right)

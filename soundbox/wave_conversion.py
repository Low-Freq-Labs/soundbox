"""Read historical WAVE identities and inspect original RIFF layouts."""
from copy import deepcopy
import math
import os
from pathlib import Path
import struct
from uuid import UUID

from .analysis import validate_result

FORMAT = 'soundbox-float-wave-to-pcm24-v1'
KEY = 'wave_conversions'
SCALE = 8388608


def validate_receipt(receipt):
    required={'format','operation_id','track_id','path','before_sha256','before_epoch','after_sha256',
              'size','stage','frames','sample_rate','channels','peak','gain','gain_db','max_error','clipped_samples'}
    if (not isinstance(receipt,dict) or set(receipt) not in (required,required|{'epoch'})
            or receipt.get('format') != FORMAT):raise ValueError('Unknown WAVE conversion receipt')
    for field in ('operation_id','track_id','path','stage'):
        if not isinstance(receipt[field],str) or not receipt[field] or '\0' in receipt[field]:
            raise ValueError('Invalid WAVE conversion identity')
    if str(UUID(receipt['operation_id'])) != receipt['operation_id']:
        raise ValueError('Invalid WAVE conversion operation')
    path,stage=Path(receipt['path']),Path(receipt['stage'])
    if (not path.is_absolute() or '..' in path.parts or stage.parent!=path.parent
            or not stage.name.startswith('.soundbox-wave-') or '..' in stage.parts):
        raise ValueError('Invalid WAVE conversion paths')
    for field in ('before_sha256','after_sha256'):
        value=receipt[field]
        if not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):
            raise ValueError('Invalid WAVE conversion digest')
    for field in ('before_epoch','epoch'):
        if field not in receipt:continue
        value=receipt[field]
        if not isinstance(value,list) or len(value)!=5 or any(type(n) is not int or n < 0 for n in value):
            raise ValueError('Invalid WAVE conversion epoch')
    for field in ('frames','sample_rate','channels','size','clipped_samples'):
        if type(receipt[field]) is not int:raise ValueError('Invalid WAVE conversion framing')
    if (not 8000<=receipt['sample_rate']<=192000 or not 1<=receipt['channels']<=8
            or not 0<receipt['frames']<=receipt['sample_rate']*86400 or receipt['size']<44
            or not 0<=receipt['clipped_samples']<=receipt['frames']*receipt['channels']
            or 'epoch' in receipt and receipt['epoch'][2]!=receipt['size']):
        raise ValueError('Invalid WAVE conversion frame mapping')
    for field in ('peak','gain','gain_db','max_error'):
        if type(receipt[field]) not in (int,float) or not math.isfinite(receipt[field]):
            raise ValueError('Invalid WAVE conversion signal proof')
    if (receipt['peak']<0 or not 0<receipt['gain']<=1 or not 0<=receipt['max_error']<=1/SCALE
            or abs(receipt['gain_db']-20*math.log10(receipt['gain']))>1e-9):
        raise ValueError('Invalid WAVE conversion gain/rounding proof')


def layout(path):
    """Keep the complete ordered RIFF directory, including repeated tag chunks."""
    path = Path(path)
    if path.suffix.lower() != '.wav':return None
    with path.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        header = stream.read(12)
        if len(header) != 12 or header[:4] != b'RIFF' or header[8:] != b'WAVE':return None
        if struct.unpack_from('<I', header, 4)[0]+8 != size:raise ValueError('Incomplete WAVE container')
        chunks = []; position = 12
        for _ in range(256):
            if position == size:break
            if position+8 > size:raise ValueError('Truncated WAVE chunk')
            stream.seek(position); raw = stream.read(8); length = struct.unpack_from('<I', raw, 4)[0]
            end = position+8+length+(length & 1)
            if end > size:raise ValueError('WAVE chunk extends past EOF')
            chunks.append((raw[:4], position+8, length)); position = end
        if position != size:raise ValueError('WAVE chunk directory exceeds the header budget')
        fmts = [c for c in chunks if c[0] == b'fmt ']; data = [c for c in chunks if c[0] == b'data']
        if len(fmts) != 1 or len(data) != 1:raise ValueError('Ambiguous WAVE audio chunks')
        _, offset, length = fmts[0]
        if not 16 <= length <= 40:raise ValueError('Unsupported WAVE format header')
        stream.seek(offset); fmt = stream.read(length)
        tag, channels, rate, byte_rate, align, bits = struct.unpack('<HHIIHH', fmt[:16])
        if tag == 65534:
            if length != 40 or struct.unpack_from('<HH', fmt, 16) != (22, bits):
                raise ValueError('Invalid extensible WAVE framing')
            if fmt[28:] != bytes.fromhex('00001000800000aa00389b71'):return None
            tag = struct.unpack_from('<I', fmt, 24)[0]
            if tag not in (1,3):return None
        elif tag not in (1,3) or bits != 32:return None
        elif length not in (16,18) or length == 18 and fmt[16:] != b'\0\0':
            raise ValueError('Unsupported 32-bit WAVE extension')
        if bits != 32:return None
        if (not 1 <= channels <= 8 or not 8000 <= rate <= 192000
                or align != channels*4 or byte_rate != rate*align or data[0][2] % align):
            raise ValueError('Unsupported 32-bit WAVE framing')
        frames = data[0][2]//align
        if not 0 < frames/rate <= 86400:raise ValueError('Unsupported WAVE duration')
        return dict(codec="pcm_s32le" if tag == 1 else "float32", chunks=chunks, channels=channels, rate=rate, frames=frames, data=data[0])


def rebind(record, receipt):
    """Transfer musical edits only through an exact, verified sample-time mapping."""
    validate_receipt(receipt)
    if record is None:return None
    validate_result(record)
    if record['path'] != receipt['path'] or record['sha256'] not in (receipt['before_sha256'],receipt['after_sha256']):
        raise ValueError('Saved analysis belongs to different conversion bytes')
    if abs(record['duration']-receipt['frames']/receipt['sample_rate']) > 1e-9:
        raise ValueError('Saved analysis timing differs from the converted WAVE')
    result = deepcopy(record)
    result.setdefault('conversion_origin',dict(sha256=record['sha256'],epoch=record['epoch'],size=record['size']))
    result.update(sha256=receipt['after_sha256'],epoch=receipt['epoch'],size=receipt['size'])
    result['wave_conversion'] = {k:receipt[k] for k in (
        'format','before_sha256','after_sha256','gain','gain_db','max_error','clipped_samples')}
    for field in ('grid_draft','cue_draft'):
        if result.get(field) is not None:result[field]['base_sha256'] = result['sha256']
    validate_result(result)
    return result


def acknowledged(settings, job):
    saved=settings.get(KEY,[])
    if not isinstance(saved,list):raise ValueError('Invalid saved WAVE conversion receipts')
    result={};captured={(t['id'],t['path']) for t in job['tracks']}
    for receipt in saved:
        validate_receipt(receipt)
        if receipt['operation_id']!=job['id']:continue
        if (receipt['track_id'],receipt['path']) not in captured:
            raise ValueError('Saved WAVE conversion changed its import identity')
        if 'epoch' not in receipt:raise ValueError('WAVE conversion acknowledgement is incomplete')
        if receipt['track_id'] in result:
            raise ValueError('Ambiguous WAVE conversion acknowledgement')
        result[receipt['track_id']]=receipt['after_sha256']
    return result

"""Read-only format observations for the common CDJ profile."""
from dataclasses import asdict
from pathlib import Path

from .media_probe import read_media_header
from .wave_conversion import layout

PROFILE='cdj-2000-and-3000-v1'


def inspect(path):
    """Inspect real container/codec headers, never filename or cached RB fields."""
    path=Path(path)
    from mutagen import MutagenError
    try:
        header=read_media_header(path)
    except (ValueError,MutagenError) as exc:
        info=layout(path) if path.suffix.lower()=='.wav' else None
        if info is None:
            return dict(profile=PROFILE,status='unchecked',reason=str(exc))
        if info['channels'] not in (1,2):return dict(profile=PROFILE,status='unsupported',reason='Automatic downmixing needs a channel-layout choice')
        return dict(profile=PROFILE,status='convert',reason='32-bit floating-point WAVE' if info['codec']=='float32' else '32-bit integer WAVE',
                    codec=info['codec'],sample_rate=info['rate'],channels=info['channels'],bits=32,
                    duration=info['frames']/info['rate'])
    facts=asdict(header);facts['duration']=float(header.duration)
    reason=''
    if header.channels not in (1,2):
        return dict(profile=PROFILE,status='unsupported',reason='Automatic downmixing needs a channel-layout choice',**facts)
    if header.codec in ('mp3','aac'):
        # MPEG-1 Layer III and MPEG-4 AAC LC overlap both published profiles.
        # Other clocks/versions are conversion candidates, not false passes.
        if header.codec=='mp3':
            from mutagen.mp3 import MPEGInfo
            with path.open('rb') as stream:info_mpeg=MPEGInfo(stream)
            valid=info_mpeg.version==1 and 32000<=info_mpeg.bitrate<=320000
        else:
            from mutagen.mp4 import MP4Info
            from mutagen.mp4._atom import Atoms
            with path.open('rb') as stream:
                info_mp4=MP4Info();info_mp4.load(Atoms(stream),stream)
            valid=16000<=info_mp4.bitrate<=320000
        if not valid or header.sample_rate not in (44100,48000):
            reason='Compressed audio parameters outside the common player profile'
    elif header.family not in ('wav','aiff'):
        reason='This lossless container is unsupported on the original CDJ-2000'
    elif header.sample_rate not in (44100,48000):
        reason='PCM sample rate exceeds the common 44.1/48 kHz profile'
    elif header.wave_format_tag==65534:
        reason='Canonical PCM WAVE header needed for the conservative common profile'
    return dict(profile=PROFILE,status='convert' if reason else 'compatible',reason=reason,**facts)
